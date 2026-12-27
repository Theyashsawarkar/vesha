"""Accounts, profiles, folder rules and usage.

Every account is a Claude Code *profile*: a config folder Claude Code uses
when CLAUDE_CONFIG_DIR points at it. The account you were already signed in
to keeps ~/.claude as its profile ("main"); every other account gets
~/.local/state/vesha/profiles/<name>. A login lives in exactly one profile:
Claude Code rotates refresh tokens, so two copies of one login would sign
each other out.

Your shared setup (CLAUDE.md, settings, skills, plugins, agents, commands,
and, by default, conversation history) is linked from ~/.claude into every
other profile, so each account behaves the same.
"""
import contextlib
import fcntl
import functools
import json
import os
import re
import shutil
import threading
import time
import tomllib

HOME = os.path.expanduser("~")
# Accounts and profiles live in the state folder: ~/.local/share/vesha is where
# installers (kosha, install.sh) put vesha itself.
DATA = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local/state"), "vesha")
LEGACY = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share"), "vesha")   # before v0.1.1
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache"), "vesha")
CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "vesha", "config.toml")
MAIN_DIR = os.path.join(HOME, ".claude")
MAIN_JSON = os.path.join(HOME, ".claude.json")
PROFILES = os.path.join(DATA, "profiles")
STATE = os.path.join(DATA, "accounts.json")
BIN = os.path.join(HOME, ".local", "bin")

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"   # Claude Code's public OAuth client
BETA = "oauth-2025-04-20"
UA = "vesha/0.1 (+https://github.com/Theyashsawarkar/vesha)"

# Shared from ~/.claude into every other profile.
SHARED = ["CLAUDE.md", "settings.json", "skills", "plugins", "agents", "commands", "output-styles", "keybindings.json"]
HISTORY = ["projects", "history.jsonl", "todos", "file-history", "plans"]

DEFAULTS = {"warn_at": 85, "switch_at": 95, "auto": True, "share_history": True, "usage_ttl": 180, "check_every": 120}
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class VeshaError(Exception):
    pass


class RateLimited(VeshaError):
    """The usage endpoint said 429: ask that account again only after a while."""


def config():
    conf = dict(DEFAULTS)
    try:
        with open(CONFIG, "rb") as f:
            conf.update(tomllib.load(f).get("vesha", {}))
    except (OSError, tomllib.TOMLDecodeError):
        pass
    return conf


# ===================================================================== state
def migrate():
    """Moves accounts and profiles from where v0.1.0 kept them (the folder
    vesha itself installs into) to DATA. Once, and only out of a folder that
    isn't a checkout."""
    old = os.path.join(LEGACY, "accounts.json")
    if not os.path.exists(old) or os.path.exists(STATE) or os.path.isdir(os.path.join(LEGACY, ".git")):
        return
    if any(d.startswith(LEGACY + os.sep) for d in running_profiles()):
        return   # a session runs on an old profile: move once it's gone
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    for item in ("accounts.json", "profiles"):
        if os.path.lexists(os.path.join(LEGACY, item)):
            os.replace(os.path.join(LEGACY, item), os.path.join(DATA, item))
    try:
        os.rmdir(LEGACY)   # only if nothing else is left
    except OSError:
        pass


_changing = threading.local()   # .now: this thread holds the lock


@contextlib.contextmanager
def changing(st=None, wait=True):
    """Around everything that moves a login or changes the accounts: one at a
    time, over every vesha on the machine, and on the accounts as they are
    *now*: `st` is read again first, because it may date from before a
    question, a browser sign-in or an hour in the switcher, and the watcher
    switches meanwhile. A switch that was cut off is finished first."""
    if getattr(_changing, "now", False):
        yield
        return
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "accounts.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        _changing.now = True
        try:
            with contextlib.suppress(FileNotFoundError):
                os.remove(_swap_file() + ".vesha-tmp")   # a note cut off while it was written: it holds logins
            _finish_swap()
            if st is not None and os.path.exists(STATE):
                fresh = load()
                st.clear()
                st.update(fresh)
            yield
        finally:
            _changing.now = False


def one_at_a_time(fn):
    @functools.wraps(fn)
    def locked(st, *args, **kw):
        with changing(st):
            return fn(st, *args, **kw)
    return locked


def _swap_file():
    return os.path.join(DATA, "swap.json")


def load():
    migrate()
    end = time.time() + 10
    while not getattr(_changing, "now", False) and os.path.exists(_swap_file()) and time.time() < end:
        # a switch under way (gone in a moment: no need to wait for the lock, which it keeps longer), or one that was cut off
        try:
            with changing(wait=False):
                break
        except BlockingIOError:
            time.sleep(0.01)
        except OSError:
            break   # a full disk may keep it unfinished: reading, and starting claude, go on
    try:
        with open(STATE) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.setdefault("accounts", {})
    st.setdefault("folders", {})
    st.setdefault("default", None)
    return st


def write_private(path, data, sync=False, **dump):
    """Writes JSON readable only by you (0600 from creation), atomically."""
    tmp = path + ".vesha-tmp"
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)   # one left behind, or a link: never written through
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(data, f, **dump)
        if sync:
            f.flush()
            os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def save(st):
    os.makedirs(DATA, exist_ok=True)
    write_private(STATE, st, indent=2, sort_keys=True)


def check_name(name):
    if not NAME.match(name or ""):
        raise VeshaError(f"“{name}” isn't a good name: lowercase letters, digits, - and _, up to 32")
    return name


# ===================================================================== profiles
def profile_dir(st, name):
    a = st["accounts"].get(name)
    if not a:
        raise VeshaError(f"no account called {name}")
    return MAIN_DIR if a.get("main") else os.path.join(PROFILES, name)


def env_for(st, name):
    """The environment changes that make Claude Code use this account."""
    d = profile_dir(st, name)
    return {} if d == MAIN_DIR else {"CLAUDE_CONFIG_DIR": d}


def read_credentials(d):
    try:
        with open(os.path.join(d, ".credentials.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_profile_json(d):
    path = MAIN_JSON if d == MAIN_DIR else os.path.join(d, ".claude.json")
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def identity(d):
    """What Claude Code knows about the account signed in to this profile."""
    cj = read_profile_json(d).get("oauthAccount") or {}
    cred = (read_credentials(d) or {}).get("claudeAiOauth") or {}
    plan = (cred.get("subscriptionType") or "").capitalize()
    tier = cred.get("rateLimitTier") or ""
    m = re.search(r"max_(\d+)x", tier)
    if m:
        plan = f"Max ({m.group(1)}x)"
    return {"email": cj.get("emailAddress", ""), "name": cj.get("displayName") or cj.get("fullName", ""),
            "org": cj.get("organizationName", ""), "plan": plan or "–", "uuid": cj.get("accountUuid", ""),
            "signed_in": bool(cred.get("refreshToken") or cred.get("accessToken")),
            "login_expires": (cred.get("refreshTokenExpiresAt") or 0) / 1000 or None}


EXPIRING_DAYS = 7   # a login this close to its end is "expiring": vesha login signs it in again


def login_state(st, name):
    """("signed_out" | "expiring" | "ok", seconds left or None) for an
    account's login. A login ends a fixed time after its sign-in (renewing
    the access token doesn't move that), so only signing in again extends it."""
    # (only the small file: .claude.json grows to hundreds of KB, and every list asks this for every account)
    cred = (read_credentials(profile_dir(st, name)) or {}).get("claudeAiOauth") or {}
    if not (cred.get("refreshToken") or cred.get("accessToken")):
        return "signed_out", None
    exp = (cred.get("refreshTokenExpiresAt") or 0) / 1000
    if not exp:
        return "ok", None
    left = exp - time.time()
    if left <= 0:
        return "signed_out", None
    return ("expiring" if left < EXPIRING_DAYS * 86400 else "ok"), left


def needs_login(st):
    """The accounts to sign in again, most urgent first: signed out, then the
    expiring ones by how soon they end. [(name, state, seconds left or None)]"""
    out = []
    for n in st["accounts"]:
        state, left = login_state(st, n)
        if state != "ok":
            out.append((n, state, left))
    return sorted(out, key=lambda x: (x[1] != "signed_out", x[2] or 0))


def days_left(left):
    """Seconds left as words: "2 days", "1 day", "5 hours", "expired"."""
    if left is None:
        return "no end date"
    if left <= 0:
        return "expired"
    if left < 86400:
        h = max(1, int(left // 3600))
        return f"{h} hour{'s' if h != 1 else ''}"
    d = max(1, round(left / 86400))
    return f"{d} day{'s' if d != 1 else ''}"


def staging_dir(name):
    """An empty, private folder for signing `name` in again. The new login
    lands here first and moves into the account's profile only once it's
    checked (install_login), so a cancelled sign-in or the wrong account
    picked in the browser leaves the old login as it was. What a killed
    sign-in left behind goes first: it may hold a login."""
    clean_staging()
    d = os.path.join(DATA, "signin", f"{name}-{os.getpid()}-{int(time.time() * 1000)}")
    os.makedirs(d, mode=0o700)
    return d


def clean_staging():
    base = os.path.join(DATA, "signin")
    for x in os.listdir(base) if os.path.isdir(base) and not os.path.islink(base) else ():
        try:
            pid, born = (int(v) for v in x.rsplit("-", 2)[1:])
        except ValueError:
            pid, born = 0, 0
        if not pid or not os.path.exists(f"/proc/{pid}") or time.time() - born / 1000 > 3600:
            shutil.rmtree(os.path.join(base, x), ignore_errors=True)


def _is(a, who):
    """Is `who` (identity) the account recorded as `a`? What isn't known on either side doesn't count against it."""
    return not (a.get("email") and who["email"]) or (
        a["email"].lower() == who["email"].lower() and (not a.get("org") or not who["org"] or a["org"] == who["org"]))


def check_owner(st, name):
    """Raises when the login where `name`'s should be is another account's and
    the only one there is: it's never overwritten or deleted unseen."""
    d = profile_dir(st, name)
    who = identity(d)
    if not who["signed_in"] or _is(st["accounts"][name], who):
        return
    way = "run vesha repair first"
    for other, a in st["accounts"].items():
        if other != name and a.get("email") and _is(a, who):
            own = identity(profile_dir(st, other))
            if own["signed_in"] and _is(a, own):
                return   # a copy: that account has its own
            way = f"sign {other} in first (vesha login {other})" if not own["signed_in"] and d != MAIN_DIR else way
    raise VeshaError(f"{d.replace(HOME, '~')} holds {who['email']}'s login ({who['org'] or 'no org'}), not {name}'s: {way}")


@one_at_a_time
def install_login(st, name, staged):
    """Moves the login signed in to `staged` into `name`'s profile (or
    ~/.claude for the active account), replacing the old one in one step:
    running sessions use it from their next request. Refuses, leaving the old
    login untouched, when the sign-in didn't finish or picked another account.
    Removes `staged` either way. Returns the identity signed in."""
    try:
        a = st["accounts"].get(name)
        if a is None:
            raise VeshaError(f"no account called {name}")
        who = identity(staged)
        if not who["signed_in"]:
            raise VeshaError("the sign-in didn't finish: the old login is kept")
        d = profile_dir(st, name)   # where its login is now: a switch may have come while the browser was open
        was, now = (read_profile_json(x).get("oauthAccount") or {} for x in (d, staged))
        renamed = was.get("organizationUuid") and was.get("organizationUuid") == now.get("organizationUuid") \
            and (a.get("email") or "").lower() == who["email"].lower()
        if not renamed:
            check_owner(st, name)
        if a.get("email") and not who["email"]:
            raise VeshaError("the new login doesn't say whose it is: the old login is kept")
        if a.get("email") and not renamed and not _is(a, who):
            raise VeshaError(f"that's {who['email']} ({who['org'] or 'no org'}), not {name} ({a['email']}): "
                             f"the old login is kept; sign in again and pick {a['email']}")
        for other, o in st["accounts"].items():
            if other != name and o.get("email") and (o.get("email"), o.get("org")) == (who["email"], who["org"]):
                raise VeshaError(f"that's {other}'s account ({who['email']}): the old login is kept")
        if d != MAIN_DIR:
            link_shared(d, config()["share_history"])
        dst = os.path.join(d, ".credentials.json")
        new_cred = read_credentials(staged)

        def put():
            # the login only: MCP servers' and plugins' logins in the same file stay
            write_private(dst, {**(read_credentials(d) or {}), **new_cred})
        put()
        _set_identity(MAIN_JSON if d == MAIN_DIR else os.path.join(d, ".claude.json"),
                      read_profile_json(staged).get("oauthAccount"))
        # a session renewing the old token as we swapped would write it back over the new login
        time.sleep(0.8)
        if not _same_login(read_credentials(d), new_cred):
            put()
        a.update(email=who["email"], org=who["org"], plan=who["plan"])
        save(st)
        return who
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def login_copied(d, refresh_token):
    """Whether another profile (or ~/.claude) holds this same login."""
    dirs = [MAIN_DIR] + ([os.path.join(PROFILES, x) for x in os.listdir(PROFILES)] if os.path.isdir(PROFILES) else [])
    for other in dirs:
        if os.path.realpath(other) != os.path.realpath(d):
            if ((read_credentials(other) or {}).get("claudeAiOauth") or {}).get("refreshToken") == refresh_token:
                return True
    return False


def login_problems(st):
    """{name: [problem]}: profiles now signed in to a different account than
    the one added (claude-swap or a /login inside it changed it), and logins
    copied between profiles (they share a refresh token: when one renews it,
    the other is logged out)."""
    out, seen = {}, {}
    for n, a in st["accounts"].items():
        d = profile_dir(st, n)
        who = identity(d)
        if not who["signed_in"]:
            continue
        if a.get("email") and (who["email"], who["org"]) != (a.get("email"), a.get("org")):
            out.setdefault(n, []).append(
                f"now signed in to {who['email']} ({who['org'] or 'no org'}), not the account added as {n}: "
                f"another tool or a /login changed it")
        rt = ((read_credentials(d) or {}).get("claudeAiOauth") or {}).get("refreshToken")
        if rt and rt in seen:
            out.setdefault(n, []).append(f"holds a copy of {seen[rt]}'s login: when one renews it, the other is logged out")
        elif rt:
            seen[rt] = n
    return out


def _refresh_token(path):
    try:
        with open(path) as f:
            return (json.load(f).get("claudeAiOauth") or {}).get("refreshToken")
    except (OSError, ValueError):
        return None


def _set_identity(json_path, oauth):
    """Writes who is signed in (oauthAccount) into a profile's .claude.json,
    keeping everything else in it."""
    try:
        with open(json_path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if oauth:
        data["oauthAccount"] = oauth
    else:
        data.pop("oauthAccount", None)
    write_private(json_path, data, indent=2)


def _token(cred):
    """What this login is renewed with, or ''. Claude keeps the file of a login
    that has ended and empties it; MCP servers' logins may be all that's left."""
    o = (cred or {}).get("claudeAiOauth") or {}
    return o.get("refreshToken") or o.get("accessToken") or ""


def _same_login(a, b):
    """Are these credentials one login, renewed or not? A renewal gives it new
    tokens and leaves the day it ends alone (Claude works it out again, so
    give or take a few seconds)."""
    if not _token(a) or not _token(b):
        return False
    return _token(a) == _token(b) or bool(_ends(a) and _ends(b)) and abs(_ends(a) - _ends(b)) < 5000


def _ends(cred):
    return ((cred or {}).get("claudeAiOauth") or {}).get("refreshTokenExpiresAt") or 0


def _whose(new, old, new_id=None):
    """For a switch from `old` to `new`: tells which of the two credentials
    found somewhere are ("new", "old" or None), renewed or not. The token
    says it; else the day it ends. Two accounts signed in one right after the
    other end within seconds: then the nearer end. Within one second that
    can't tell either, and it's no guess: None, unless the folder already
    names the new account (`who`), which is written after its login."""
    def whose(cred, who=None):
        for side, login in (("new", new), ("old", old)):
            if _token(cred) and _token(cred) == _token(login):
                return side
        off = {side: abs(_ends(cred) - _ends(login)) for side, login in (("new", new), ("old", old)) if _same_login(cred, login)}
        if len(off) == 2 and abs(off["new"] - off["old"]) < 1000:
            return "new" if who and who == new_id else None
        return min(off, key=off.get) if off else None
    return whose


def _swap_note():
    """What swap.json says, or None. One that makes no sense is set aside: it may hold a login."""
    try:
        with open(_swap_file()) as f:
            p = json.load(f)
        ok = isinstance(p["new"], dict) and NAME.match(p["name"]) and (p["main"] is None or NAME.match(p["main"])) and _token(p["new"]) \
            and all(p[k] is None or isinstance(p[k], dict) for k in ("old", "old_id", "new_id"))
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        os.replace(_swap_file(), _swap_file() + ".bad")
        return None
    return p


def _finish_swap(st=None):
    """Carries out the switch written down in swap.json, whole or from where
    it was cut off, and forgets it. The files are the truth: Claude renews
    logins in them meanwhile, so a login comes from the note only when no
    file holds it any more. Every step can be done twice."""
    p = _swap_note()
    if not p:
        return
    st = load() if st is None else st
    name, main, accs = p["name"], p["main"], st["accounts"]
    active = next((n for n, a in accs.items() if a.get("main")), None)
    if name in accs and active != name:   # (else it was done, up to forgetting it)
        src, dst = os.path.join(PROFILES, name), os.path.join(PROFILES, main) if main else None
        whose = _whose(p["new"], p["old"], p["new_id"])
        found = {d: read_credentials(d) for d in (MAIN_DIR, src, dst) if d}
        side = {d: whose(c, read_profile_json(d).get("oauthAccount")) for d, c in found.items()}
        if _token(found[src]):
            side[src] = "new"   # its own folder, which nothing has moved yet
        here = found[MAIN_DIR]

        def latest(which, noted):
            """The login as it is now: the last renewed of the files that hold it, else the note's."""
            return max((found[d] for d in found if side[d] == which), default=noted,
                       key=lambda c: (c.get("claudeAiOauth") or {}).get("expiresAt") or 0)
        new, old = latest("new", p["new"]), latest("old", p["old"])
        if active != main or (_token(here) and not side[MAIN_DIR]):
            # Something else switched since (an older vesha, a /login): only see that neither login is gone. Each goes to
            # its own profile, the incoming one first: it may sit in the folder that became the other's.
            for n, d, which, login, who in ((name, src, "new", new, p["new_id"]), (main, dst, "old", old, p["old_id"])):
                if n in accs and _token(login) and which not in (side[MAIN_DIR], side[d]) \
                        and (not _token(found[d]) or side[d] == "new"):   # (a newer sign-in there stays)
                    os.makedirs(d, mode=0o700, exist_ok=True)
                    write_private(os.path.join(d, ".credentials.json"), login)
                    _set_identity(os.path.join(d, ".claude.json"), who)
        else:
            if new != p["new"] or old != p["old"]:   # renewed since: the note must not know less than the files it's for
                write_private(_swap_file(), {**p, "new": new, "old": old}, sync=True)
            if main:
                # the target's profile folder becomes the old account's profile
                if os.path.isdir(src) and not os.path.lexists(dst):
                    os.replace(src, dst)
                os.makedirs(dst, mode=0o700, exist_ok=True)
                if old:
                    write_private(os.path.join(dst, ".credentials.json"), old)
                elif os.path.exists(os.path.join(dst, ".credentials.json")):
                    os.remove(os.path.join(dst, ".credentials.json"))
                _set_identity(os.path.join(dst, ".claude.json"), p["old_id"])
            if side[MAIN_DIR] != "new":   # replaced in one step, so a running claude never reads half a login
                os.makedirs(MAIN_DIR, exist_ok=True)
                write_private(os.path.join(MAIN_DIR, ".credentials.json"), new)
            _set_identity(MAIN_JSON, p["new_id"])
            if main:
                accs[main]["main"] = False
            else:
                shutil.rmtree(src, ignore_errors=True)
            accs[name]["main"] = True
            st["default"] = name
            st["switched_at"] = time.time()   # the live feed ignores the old login's numbers after this
            save(st)
    os.remove(_swap_file())


@one_at_a_time
def activate(st, name, force=False):
    """Makes `name` the active account. Its login moves into ~/.claude, which
    every `claude` reads (running sessions too, from their next request), and
    the login that was there moves to its own profile. Logins are moved,
    never left copied (ADR 9). Returns the account that was active."""
    accs = st["accounts"]
    if name not in accs:
        raise VeshaError(f"no account called {name}")
    main = next((n for n, a in accs.items() if a.get("main")), None)
    if main == name:
        st["default"] = name
        save(st)
        return name
    src = os.path.join(PROFILES, name)
    if not os.path.exists(os.path.join(src, ".credentials.json")):
        raise VeshaError(f"{name} isn't signed in: vesha login {name}")
    busy = running_profiles().get(os.path.realpath(src), 0)
    if busy and not force:
        raise VeshaError(f"{busy} claude session{'s' if busy != 1 else ''} run{'s' if busy == 1 else ''} as {name} in its own "
                         f"profile and would lose {'its' if busy == 1 else 'their'} login: close {'it' if busy == 1 else 'them'}, "
                         f"or vesha switch {name} --force")
    main_cred = os.path.join(MAIN_DIR, ".credentials.json")
    if main is None and os.path.exists(main_cred):
        raise VeshaError("~/.claude holds a login vesha doesn't know: vesha add <name> --current first")
    old_cred = None
    if main:
        old_cred = read_credentials(MAIN_DIR)
        if old_cred is None and os.path.exists(main_cred):
            raise VeshaError("can't read the login in ~/.claude/.credentials.json: look at that file first")
        # Claude renews a token by rewriting ~/.claude's file: don't swap in the
        # middle of that (the renewed old login would land on top of the new one).
        exp = ((old_cred or {}).get("claudeAiOauth") or {}).get("expiresAt", 0) / 1000
        if running_profiles().get(os.path.realpath(MAIN_DIR)) and 0 < exp - time.time() < 120 and not force:
            raise VeshaError("Claude is about to renew the active login: try again in two minutes")
        dst = os.path.join(PROFILES, main)
        if os.path.lexists(dst):
            raise VeshaError(f"{dst.replace(HOME, '~')} is in the way: move it aside first")
    new_cred = read_credentials(src)
    if not _token(new_cred):
        raise VeshaError(f"{name} is signed out: vesha login {name}")
    # Both logins are written down first: from here on, whatever cuts this
    # off (a crash, a full disk), the next vesha finishes it.
    write_private(_swap_file(), {"name": name, "main": main, "old": old_cred, "new": new_cred,
                                 "old_id": read_profile_json(MAIN_DIR).get("oauthAccount") if main else None,
                                 "new_id": read_profile_json(src).get("oauthAccount")}, sync=True)
    _finish_swap(st)
    if not accs[name].get("main"):
        raise VeshaError(f"~/.claude changed at that very moment: nothing was switched, try vesha switch {name} again")
    if main is None:
        return None
    # a claude that was renewing the old token as we swapped would have
    # written it over the new login: put things right if so
    time.sleep(0.8)
    now = read_credentials(MAIN_DIR)
    if now is not None and _whose(new_cred, old_cred)(now) != "new":
        if _token(now):   # the old account, renewed: that's the copy to keep. (Emptied: it could not be renewed.)
            write_private(os.path.join(dst, ".credentials.json"), now)
        write_private(main_cred, new_cred)
    return main


def repair_plan(st):
    """What `vesha repair` would do: [(description, action)] where action is
    a callable applying it to st. Covers a profile whose login another tool
    (claude-swap, a /login) replaced with a different account's."""
    plan = []
    by_identity = {(a.get("email"), a.get("org")): n for n, a in st["accounts"].items() if a.get("email")}
    for n, a in list(st["accounts"].items()):
        d = profile_dir(st, n)
        who = identity(d)
        if not who["signed_in"] or not a.get("email") or (who["email"], who["org"]) == (a.get("email"), a.get("org")):
            continue
        owner = by_identity.get((who["email"], who["org"]))
        if owner and owner != n and a.get("main"):
            def swap(st, lost=n, owner=owner):
                trash = os.path.join(DATA, "trash", f"{owner}-{int(time.time())}")
                src = os.path.join(PROFILES, owner)
                if os.path.isdir(src):
                    os.makedirs(os.path.dirname(trash), mode=0o700, exist_ok=True)
                    os.replace(src, trash)
                st["accounts"][owner]["main"] = True
                st["accounts"][lost]["main"] = False   # its profile is made when it signs in again
                if st["default"] == lost:
                    st["default"] = owner
                cache = _cache()   # the numbers cached for lost were owner's
                cache.pop(lost, None)
                _save_cache(cache)
            plan.append((f"~/.claude now holds {owner}'s login ({who['email']}): {owner} becomes the account in ~/.claude, "
                         f"its old profile (a copy of the same login) goes to {os.path.join(DATA, 'trash').replace(HOME, '~')}, "
                         f"and {n} needs signing in again (vesha login {n})", swap))
        elif not owner:
            def adopt(st, n=n, who=who):
                st["accounts"][n].update(email=who["email"], org=who["org"], plan=who["plan"])
            plan.append((f"{n}'s profile now holds {who['email']} ({who['org'] or 'no org'}): record {n} as that account", adopt))
    return plan


def link_shared(d, share_history=True):
    """Links ~/.claude's shared setup into a profile (never over real files)."""
    os.makedirs(d, exist_ok=True)
    os.chmod(d, 0o700)
    for item in SHARED + (HISTORY if share_history else []):
        src, dst = os.path.join(MAIN_DIR, item), os.path.join(d, item)
        if not os.path.lexists(src):
            if item in ("projects", "todos", "file-history", "plans"):
                os.makedirs(src, exist_ok=True)
            else:
                continue
        if os.path.islink(dst):
            if os.readlink(dst) == src:
                continue
            os.remove(dst)
        elif os.path.exists(dst):
            continue   # the profile has its own: leave it
        os.symlink(src, dst)


@one_at_a_time
def adopt_main(st, name):
    """Registers the account already signed in to ~/.claude, in place."""
    if any(a.get("main") for a in st["accounts"].values()):
        raise VeshaError("the account in ~/.claude is already added")
    who = identity(MAIN_DIR)
    if not who["signed_in"]:
        raise VeshaError("Claude Code isn't signed in yet: run `claude` and sign in, or `vesha add <name>`")
    st["accounts"][check_name(name)] = {"main": True, "email": who["email"], "org": who["org"], "plan": who["plan"],
                                        "added": int(time.time()), "paused": False}
    st["default"] = st["default"] or name
    save(st)
    return who


def new_profile(st, name):
    check_name(name)
    if name in st["accounts"]:
        raise VeshaError(f"there's already an account called {name}")
    d = os.path.join(PROFILES, name)
    link_shared(d, config()["share_history"])
    return d


@one_at_a_time
def register(st, name, d):
    if name in st["accounts"]:
        raise VeshaError(f"there's already an account called {name}")
    who = identity(d)
    if not who["signed_in"]:
        raise VeshaError("no login in the profile: the sign-in didn't finish")
    for other, a in st["accounts"].items():
        if who["email"] and a.get("email") == who["email"] and who["org"] == a.get("org"):
            raise VeshaError(f"that's the same account as {other} ({who['email']})")
    st["accounts"][name] = {"main": False, "email": who["email"], "org": who["org"], "plan": who["plan"],
                            "added": int(time.time()), "paused": False}
    st["default"] = st["default"] or name
    save(st)
    return who


def remove_successor(st, name):
    """The account that takes ~/.claude when `name`, the account in it, is
    removed: the next one after it that isn't paused and is signed in; None
    when there's none (then ~/.claude is signed out instead)."""
    names = list(st["accounts"])
    i = names.index(name) if name in names else -1
    for k in range(1, len(names) + 1):
        n = names[(i + k) % len(names)]
        if n != name and not st["accounts"][n].get("main") and can_take_over(st, n):
            return n
    return None


def remove_plan(st, name):
    """What `vesha remove name` will do, for the warning shown before it asks:
    (successor or None, [sentence])."""
    a = st["accounts"].get(name)
    if not a:
        raise VeshaError(f"no account called {name}")
    if not a.get("main"):
        return None, [f"its profile and its login ({os.path.join(PROFILES, name).replace(HOME, '~')}) are deleted"]
    live = running_profiles().get(os.path.realpath(MAIN_DIR), 0)
    sess = f"{live} running claude session{'s' if live != 1 else ''}"
    succ = remove_successor(st, name)
    if succ:
        return succ, [f"its login is the one in ~/.claude: {succ} (the next account that isn't paused) moves in, "
                      f"and {name}'s login is deleted",
                      *([f"{sess} in ~/.claude carr{'ies' if live == 1 else 'y'} on as {succ} from the next message"] if live else [])]
    return None, ["its login is the one in ~/.claude and no other account can take its place (none, or all paused): "
                  "~/.claude is signed out, so no account is signed in there",
                  *([f"{sess} in ~/.claude lose{'s' if live == 1 else ''} {'its' if live == 1 else 'their'} login"] if live else [])]


def _sign_out_main():
    """Deletes the login in ~/.claude (and who it was in ~/.claude.json). A
    claude renewing that token as it goes would write it back: delete that too."""
    main_cred = os.path.join(MAIN_DIR, ".credentials.json")
    for _ in range(2):
        try:
            os.remove(main_cred)
        except FileNotFoundError:
            pass
        _set_identity(MAIN_JSON, None)
        time.sleep(0.8)
        if not os.path.exists(main_cred):
            return


@one_at_a_time
def remove(st, name, force=False, was_main=None):
    """Forgets an account and deletes its login. The account in ~/.claude is
    never just forgotten (its login would stay there, one vesha doesn't know,
    and every switch would refuse): the next account that isn't paused moves
    in first (core.activate), or, with none, ~/.claude is signed out.
    `was_main`: what it was when the user was asked; a switch since then
    makes it another question."""
    a = st["accounts"].get(name)
    if not a:
        raise VeshaError(f"no account called {name}")
    if was_main is not None and bool(was_main) != bool(a.get("main")):
        raise VeshaError("the active account changed while you were asked: nothing was removed, run it again")
    check_owner(st, name)
    signed_out = False
    if a.get("main"):
        succ = remove_successor(st, name)
        if succ:
            activate(st, succ, force=force)   # name's login moves out to its own profile, deleted below
        else:
            _sign_out_main()
            a["main"], signed_out = False, True
            st["default"] = None
    shutil.rmtree(os.path.join(PROFILES, name), ignore_errors=True)
    del st["accounts"][name]
    st["folders"] = {f: n for f, n in st["folders"].items() if n != name}
    if st["default"] == name:
        st["default"] = next((n for n, x in st["accounts"].items() if x.get("main")), None if a.get("main") or signed_out
                             else next(iter(st["accounts"]), None))
    save(st)


@one_at_a_time
def rename(st, old, new):
    check_name(new)
    if old not in st["accounts"]:
        raise VeshaError(f"no account called {old}")
    if new in st["accounts"]:
        raise VeshaError(f"there's already an account called {new}")
    a = st["accounts"].pop(old)
    if not a.get("main"):
        os.rename(os.path.join(PROFILES, old), os.path.join(PROFILES, new))
    st["accounts"][new] = a
    st["folders"] = {f: (new if n == old else n) for f, n in st["folders"].items()}
    if st["default"] == old:
        st["default"] = new
    save(st)


# ===================================================================== which account
def resolve(st, cwd=None, env=None):
    """(account, why) for a new Claude started here: this terminal
    (VESHA_ACCOUNT), then the nearest folder rule, then the default."""
    env = os.environ if env is None else env
    forced = env.get("VESHA_ACCOUNT")
    if forced:
        if forced in st["accounts"]:
            return forced, "this terminal"
    cwd = os.path.realpath(cwd or os.getcwd())
    best = None
    for folder, name in st["folders"].items():
        f = os.path.realpath(os.path.expanduser(folder))
        if (cwd == f or cwd.startswith(f.rstrip("/") + "/")) and name in st["accounts"]:
            if best is None or len(f) > len(best[0]):
                best = (f, name)
    if best:
        return best[1], f"folder {best[0].replace(HOME, '~')}"
    if st["default"] in st["accounts"]:
        return st["default"], "the default"
    return None, "no account is active: vesha switch <account>" if st["accounts"] else "no accounts yet"


@one_at_a_time
def map_folder(st, name, folder):
    if name not in st["accounts"]:
        raise VeshaError(f"no account called {name}")
    f = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(f):
        raise VeshaError(f"{folder} isn't a folder")
    st["folders"][f.replace(HOME, "~", 1) if f.startswith(HOME) else f] = name
    save(st)
    return f


@one_at_a_time
def unmap_folder(st, folder):
    f = os.path.realpath(os.path.expanduser(folder))
    keys = [k for k in st["folders"] if os.path.realpath(os.path.expanduser(k)) == f]
    if not keys:
        raise VeshaError(f"no rule for {folder}")
    for k in keys:
        del st["folders"][k]
    save(st)


# ===================================================================== running claude
def real_claude():
    """The real claude, skipping vesha's own wrapper."""
    me = os.path.realpath(os.path.join(BIN, "claude"))
    for d in os.environ.get("PATH", "").split(":"):
        cand = os.path.join(d, "claude")
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            if os.path.realpath(cand) == me and is_shim(cand):
                continue
            if is_shim(cand):
                continue
            return cand
    raise VeshaError("Claude Code isn't installed (no `claude` on PATH)")


def is_shim(path):
    try:
        with open(path, "rb") as f:
            return b"vesha-shim" in f.read(400)
    except OSError:
        return False


def signal_bar():
    """Tells any running `vesha waybar` stream to redraw now (SIGRTMIN+12).
    Only processes whose command is exactly `… vesha waybar` get it: the
    signal's default action would end anything else. waybar itself is not
    signalled: SIGRTMIN+12 may be another module's signal there (Vayu's jyoti
    capsule uses 12), and a bar running `vesha waybar --once` watches the
    files `vesha waybar --sources` names instead."""
    import signal
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = [c.decode(errors="ignore") for c in f.read().split(b"\0") if c]
        except OSError:
            continue
        mine = len(cmd) >= 2 and cmd[-1] == "waybar" and os.path.basename(cmd[-2]) == "vesha"
        if mine:
            try:
                os.kill(int(pid), signal.SIGRTMIN + 12)
            except OSError:
                pass


def running_profiles():
    """Profiles in use by running Claude Code processes: {profile_dir: count}."""
    out = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().split(b"\0")
            if not any(os.path.basename(c.decode(errors="ignore")) in ("claude", "cli.js") for c in cmd[:2]):
                continue
            with open(f"/proc/{pid}/environ", "rb") as f:
                env = dict(e.split(b"=", 1) for e in f.read().split(b"\0") if b"=" in e)
        except OSError:
            continue
        d = env.get(b"CLAUDE_CONFIG_DIR", b"").decode() or MAIN_DIR
        out[os.path.realpath(d)] = out.get(os.path.realpath(d), 0) + 1
    return out


# ===================================================================== usage
def _cache():
    try:
        with open(os.path.join(CACHE, "usage.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _update_cache(entries):
    """Merges {name: entry} into the usage cache, the newer entry (by "at")
    winning for each account. Locked, and re-read under the lock, so the
    watcher, the bar, the switcher and every session's status line can all
    write without undoing each other."""
    os.makedirs(CACHE, exist_ok=True)
    with open(os.path.join(CACHE, "usage.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        c = _cache()
        for n, e in entries.items():
            old = c.get(n) or {}
            if e.get("at", 0) >= old.get("at", 0):
                c[n] = e
            elif "retry_at" in e:   # an older answer still carries news of a 429
                old["retry_at"], old["fails"] = e["retry_at"], e.get("fails", 1)
        tmp = os.path.join(CACHE, f"usage.json.{os.getpid()}.tmp")
        with open(tmp, "w") as f:
            json.dump(c, f)
        os.replace(tmp, os.path.join(CACHE, "usage.json"))
        return c


def _save_cache(c):
    _update_cache(c)


def _refresh(d, cred):
    """Renews an expired access token, writing the new tokens back to the
    profile's only copy. Skipped while Claude is running on the profile:
    Claude refreshes it itself, and two refreshes would race. The answer goes
    to where the login is by then: a switch may have moved it."""
    oauth = dict(cred.get("claudeAiOauth") or {})
    asked = cred
    if not oauth.get("refreshToken"):
        raise VeshaError("signed out: sign in again")
    if running_profiles().get(os.path.realpath(d)):
        raise VeshaError("token renewing in Claude")
    if login_copied(d, oauth["refreshToken"]):   # renewing would log the other copy out
        raise VeshaError("login copied in another profile: see vesha doctor")
    import urllib.error
    import urllib.request
    body = json.dumps({"grant_type": "refresh_token", "refresh_token": oauth["refreshToken"], "client_id": CLIENT_ID}).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, headers={"Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        msg = "login expired: sign in again (vesha login)" if e.code in (400, 401) else f"token renewal failed ({e.code})"
        raise VeshaError(msg) from None
    oauth["accessToken"] = data["access_token"]
    if data.get("refresh_token"):
        oauth["refreshToken"] = data["refresh_token"]
    oauth["expiresAt"] = int((time.time() + data.get("expires_in", 3600)) * 1000)
    with changing():
        for x in [d, MAIN_DIR] + ([os.path.join(PROFILES, n) for n in os.listdir(PROFILES)] if os.path.isdir(PROFILES) else []):
            now = read_credentials(x)
            if now and (now.get("claudeAiOauth") or {}).get("refreshToken") == asked["claudeAiOauth"]["refreshToken"]:
                write_private(os.path.join(x, ".credentials.json"), {**now, "claudeAiOauth": oauth})
                break   # (nowhere: it was removed or signed in again meanwhile)
    return oauth["accessToken"]


def fetch_usage(d):
    """{five_hour: {pct, resets_at}, seven_day: {...}} for one profile."""
    cred = read_credentials(d)
    if not cred:
        raise VeshaError("no login")
    oauth = cred.get("claudeAiOauth") or {}
    token = oauth.get("accessToken")
    if not token or (oauth.get("expiresAt") or 0) / 1000 < time.time() + 60:
        token = _refresh(d, cred)
    import urllib.error   # here, not at the top: `vesha waybar --once` and the wrapper never need it
    import urllib.request
    req = urllib.request.Request(USAGE_URL, headers={"Authorization": f"Bearer {token}", "anthropic-beta": BETA,
                                                     "User-Agent": UA, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise VeshaError("login expired: sign in again") from None
        if e.code == 429:
            raise RateLimited("asked too often: try again in a minute") from None
        raise VeshaError(f"usage unavailable ({e.code})") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise VeshaError("offline") from e
    out = {}
    for key in ("five_hour", "seven_day", "seven_day_opus"):
        w = data.get(key)
        if isinstance(w, dict) and w.get("utilization") is not None:
            out[key] = {"pct": round(float(w["utilization"])), "resets_at": w.get("resets_at")}
    return out


def usage(st, names=None, fresh=False, on_start=None, on_done=None, ttl=None):
    """{name: usage dict or VeshaError}, cached for ttl (usage_ttl) seconds.
    An account the endpoint rate-limited isn't asked again until its backoff
    ends (1, 2, 4... up to 15 minutes), even with fresh: its last numbers come
    back marked stale instead, since asking again only extends the limit."""
    names = list(names or st["accounts"])
    ttl = config()["usage_ttl"] if ttl is None else ttl
    cache = _cache()
    now = time.time()
    out, ask = {}, []
    for n in names:
        hit = cache.get(n)
        if hit and "usage" in hit and (not fresh and now - hit.get("at", 0) < ttl or now < hit.get("retry_at", 0)):
            out[n] = hit["usage"] if now - hit.get("at", 0) < ttl else dict(hit["usage"], stale="asked too often: waiting")
            if on_done:
                on_done(n, out[n], True)
        else:
            ask.append(n)

    def one(n):
        if on_start:
            on_start(n)
        return fetch_usage(profile_dir(st, n))
    if ask:
        import concurrent.futures   # only when something is asked: a cached answer stays cheap
        new = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(one, n): n for n in ask}
            for f in concurrent.futures.as_completed(futs):
                n = futs[f]
                try:
                    out[n] = f.result()
                    new[n] = {"usage": out[n], "at": time.time()}
                except Exception as e:
                    out[n] = e if isinstance(e, VeshaError) else VeshaError(str(e))
                    hit = cache.get(n) or {}
                    if isinstance(e, RateLimited):
                        fails = hit.get("fails", 0) + 1
                        new[n] = dict(hit, retry_at=time.time() + min(900, 60 * 2 ** (fails - 1)), fails=fails)
                    if hit.get("usage"):   # show the last known numbers, marked stale
                        out[n] = dict(hit["usage"], stale=str(out[n]))
                if on_done:
                    on_done(n, out[n], False)
        if new:
            _update_cache(new)
    return out


def _epoch(iso):
    from datetime import datetime
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def effective(u, now=None):
    """An account's usage as far as it can be known: {window: pct}. Usage only
    grows inside a window, so old (stale) numbers are still true lower bounds
    until their window resets; a window whose reset time has passed counts
    as empty."""
    now = now or time.time()
    out = {}
    for k in ("five_hour", "seven_day"):
        w = u.get(k) if isinstance(u, dict) else None
        if isinstance(w, dict) and w.get("pct") is not None:
            r = _epoch(w.get("resets_at"))
            out[k] = 0 if r is not None and r <= now else w["pct"]
    return out


def resets_in(iso):
    """(how long until it, when it is) for an ISO time: ('1h 18m', 'today 9:40 PM'),
    ('2d 15h', 'Sat 6:00 AM'). The day reads today / tomorrow / the weekday
    within a week, else the date."""
    if not iso:
        return "", ""
    from datetime import datetime, timedelta
    try:
        when = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return "", ""
    s = max(0, when.timestamp() - time.time())
    if s >= 86400:
        rel = f"{int(s // 86400)}d {int(s % 86400 // 3600)}h"
    elif s >= 3600:
        rel = f"{int(s // 3600)}h {int(s % 3600 // 60)}m"
    else:
        rel = f"{int(s // 60)}m"
    today = datetime.now().astimezone().date()
    day = when.date()
    if day == today:
        label = "today"
    elif day == today + timedelta(days=1):
        label = "tomorrow"
    elif day < today + timedelta(days=7):
        label = when.strftime("%a")
    else:
        label = when.strftime("%b %-d")
    return rel, f"{label} {when.strftime('%-I:%M %p')}"


def can_take_over(st, name):
    """Not paused, and signed in: a login that has ended can't be switched to."""
    return not st["accounts"][name].get("paused") and login_state(st, name)[0] != "signed_out"


def best_alternative(st, use, exclude):
    """The unpaused account with the most room left (judged by the fuller of
    its 5-hour and weekly windows), other than exclude; None if every one is
    near its limit too. Last known numbers count (they are lower bounds), but
    an account with fresh ones wins a tie."""
    limit = config()["switch_at"]
    cands = []
    for n in st["accounts"]:
        u = use.get(n)
        if n == exclude or not isinstance(u, dict) or not can_take_over(st, n):
            continue
        e = effective(u)
        if "five_hour" not in e and "seven_day" not in e:
            continue
        worst = max(e.values())
        if worst >= limit:
            continue   # no room there either
        cands.append((worst, bool(u.get("stale")), e.get("five_hour", 0), n))
    return min(cands)[3] if cands else None


def free_at(u, limit, now=None):
    """When an account has room again (epoch seconds): now when it already
    has; else the latest reset among its windows at the limit (a full 5-hour
    and full week free up only when both have reset); None when that can't
    be known (no numbers, or a full window without a reset time)."""
    now = now or time.time()
    e = effective(u, now)
    if not e:
        return None
    full = [k for k, p in e.items() if p >= limit]
    if not full:
        return now
    resets = [_epoch(u[k].get("resets_at")) for k in full]
    return None if None in resets else max(resets)


def earliest_free(st, use, exclude, now=None):
    """For when every account is at its limit: (name, epoch) of the unpaused
    account, other than exclude, whose limit resets first; None when no
    other account's reset time is known. A tie goes to the one with fresh
    numbers, then the emptier 5-hour window."""
    limit = config()["switch_at"]
    cands = []
    for n in st["accounts"]:
        u = use.get(n)
        if n == exclude or not isinstance(u, dict) or not can_take_over(st, n):
            continue
        t = free_at(u, limit, now)
        if t is not None:
            cands.append((t, bool(u.get("stale")), effective(u, now).get("five_hour", 0), n))
    if not cands:
        return None
    best = min(cands)
    return best[3], best[0]


def auto_next(st, use):
    """Where automatic switching would go from the active account now:
    (name, epoch) with epoch None when that account has room, else when its
    limit resets (every account is near its limit: the one free first); None
    when there's nowhere to go. The watcher picks the same way."""
    active = st["default"]
    alt = best_alternative(st, use, active)
    if alt:
        return alt, None
    return earliest_free(st, use, active)


def next_account(st):
    """The account after the active one, skipping paused ones (`vesha switch`
    with no name, the bar's scroll): None if every other one is paused."""
    names = list(st["accounts"])
    i = names.index(st["default"]) if st["default"] in names else -1
    for k in range(1, len(names) + 1):
        n = names[(i + k) % len(names)]
        if n != st["default"] and can_take_over(st, n):
            return n
    return None


# ===================================================================== live usage
LIVE = os.path.join(CACHE, "live.json")


def _iso(epoch):
    from datetime import UTC, datetime
    return datetime.fromtimestamp(epoch, UTC).isoformat() if epoch else None


def feed(data, env=None):
    """Takes what Claude Code gives its status line (on stdin, after every
    reply) and keeps its rate_limits as that account's usage: live numbers,
    with no request of our own. Returns (account, usage) when it recorded
    something new, else None.

    A session in ~/.claude follows the active account, so right after a
    switch its status line still shows the old login's numbers until its
    next reply. Those are told apart two ways: the session's numbers haven't
    changed since before the switch, or their weekly reset time is another
    account's and not this one's."""
    env = os.environ if env is None else env
    rl = data.get("rate_limits") if isinstance(data, dict) else None
    if not isinstance(rl, dict):
        return None
    u = {}
    for k in ("five_hour", "seven_day"):
        w = rl.get(k)
        if isinstance(w, dict) and w.get("used_percentage") is not None:
            u[k] = {"pct": round(float(w["used_percentage"])), "resets_at": _iso(w.get("resets_at"))}
    if not u:
        return None
    st = load()
    d = os.path.realpath(env.get("CLAUDE_CONFIG_DIR") or MAIN_DIR)
    name = next((n for n in st["accounts"] if os.path.realpath(profile_dir(st, n)) == d), None)
    if not name:
        return None
    sig = json.dumps(u, sort_keys=True)
    sid = str(data.get("session_id") or "")
    now = time.time()
    cache = _cache()
    os.makedirs(CACHE, exist_ok=True)
    with open(os.path.join(CACHE, "live.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(LIVE) as f:
                live = json.load(f)
        except (OSError, ValueError):
            live = {}
        sessions = {k: v for k, v in live.get("sessions", {}).items() if now - v.get("at", 0) < 2 * 86400}
        prev = sessions.get(sid)
        old = False
        if d == os.path.realpath(MAIN_DIR):
            switched = st.get("switched_at", 0)
            if prev and prev.get("at", 0) < switched and prev.get("sig") == sig:
                old = True   # nothing new since the switch: the old login's numbers
            wk = _wid(u.get("seven_day", {}).get("resets_at"))
            if wk is not None:
                mine = _wid(((cache.get(name) or {}).get("usage") or {}).get("seven_day", {}).get("resets_at"))
                others = {_wid(((cache.get(n) or {}).get("usage") or {}).get("seven_day", {}).get("resets_at"))
                          for n in st["accounts"] if n != name}
                if mine is not None and wk != mine and wk in others:
                    old = True   # another account's week, not this one's
        if old or (prev and prev.get("sig") == sig and prev.get("account") == name and now - prev.get("at", 0) < 60):
            return None   # old numbers, or ones this session just gave
        sessions[sid] = {"sig": sig, "at": now, "account": name}
        live["sessions"] = sessions
        tmp = LIVE + f".{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(live, f)
        os.replace(tmp, LIVE)
    hit = cache.get(name) or {}
    if json.dumps(hit.get("usage", {}), sort_keys=True) == sig and now - hit.get("at", 0) < 30:
        return None   # nothing new, written moments ago
    _update_cache({name: {"usage": u, "at": now, "live": True}})
    return name, u


def _wid(iso):
    """A limit window, by its reset time rounded to 10 minutes (the API's
    resets_at jitters by up to a second between answers)."""
    e = _epoch(iso) if iso else None
    return round(e / 600) if e else None


def wake_watcher():
    """Asks the watcher to look now (SIGUSR1), instead of at its next tick."""
    import signal
    try:
        with open(os.path.join(CACHE, "watch.pid")) as f:
            os.kill(int(f.read().strip()), signal.SIGUSR1)
    except (OSError, ValueError):
        pass


# ===================================================================== status line
SETTINGS = os.path.join(MAIN_DIR, "settings.json")


INNER = os.path.join(DATA, "statusline.json")   # the status line vesha's feed stands in front of


def statusline_inner():
    """The status line command that was there before vesha's, if any."""
    try:
        with open(INNER) as f:
            return json.load(f).get("command") or None
    except (OSError, ValueError):
        return None


def statusline_installed():
    try:
        with open(SETTINGS) as f:
            cmd = (json.load(f).get("statusLine") or {}).get("command") or ""
    except (OSError, ValueError):
        return False
    return bool(re.search(r"\bvesha feed$", cmd))


def install_statusline(vesha_cmd):
    """Points Claude Code's status line at `vesha feed`, which records the
    live limits and then prints whatever status line was there before
    (nothing, if there was none). settings.json is shared into every
    profile, so this covers every account."""
    try:
        with open(SETTINGS) as f:
            settings = json.load(f)
    except FileNotFoundError:
        settings = {}
    except ValueError as e:
        raise VeshaError(f"~/.claude/settings.json isn't valid JSON ({e}): not touching it") from None
    sl = settings.get("statusLine") or {}
    if not statusline_installed():
        inner = sl.get("command") if sl.get("type", "command") == "command" else None
        os.makedirs(DATA, exist_ok=True)
        write_private(INNER, {"command": inner, "padding": sl.get("padding")})
    settings["statusLine"] = dict(sl, type="command", command=f"{vesha_cmd} feed")
    _write_settings(settings)


def uninstall_statusline():
    if not statusline_installed():
        return
    with open(SETTINGS) as f:
        settings = json.load(f)
    inner = statusline_inner()
    if inner:
        settings["statusLine"]["command"] = inner
    else:
        settings.pop("statusLine", None)
    _write_settings(settings)
    try:
        os.remove(INNER)
    except OSError:
        pass


def _write_settings(settings):
    path = os.path.realpath(SETTINGS)   # keep a symlink (dotfiles) a symlink
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600
    tmp = path + ".vesha-tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


# ===================================================================== claude-swap import
@one_at_a_time
def import_cswap(st, names=None):
    """Brings claude-swap's accounts across: the one signed in to ~/.claude
    becomes the main account; every other gets its own profile with its
    saved login. Returns [(name, email, kind)]."""
    root = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share"), "claude-swap")
    if not os.path.isdir(os.path.join(root, "credentials")):
        legacy = os.path.join(HOME, ".claude-swap-backup")
        root = legacy if os.path.isdir(os.path.join(legacy, "credentials")) else root
    creds_dir, conf_dir = os.path.join(root, "credentials"), os.path.join(root, "configs")
    if not os.path.isdir(creds_dir):
        raise VeshaError("no claude-swap accounts found (looked in ~/.local/share/claude-swap)")
    try:
        seq = json.load(open(os.path.join(root, "sequence.json")))
    except (OSError, ValueError):
        seq = {}
    aliases = {}
    for k, v in (seq.get("accounts") or {}).items() if isinstance(seq.get("accounts"), dict) else []:
        if isinstance(v, dict) and v.get("alias"):
            aliases[v.get("email", k)] = v["alias"]
    main_email = identity(MAIN_DIR)["email"]
    done = []

    def pick_name(email, org):
        if org.endswith("'s Organization") or not org:
            org = "personal"   # Claude names a personal account's organisation after you
        base = aliases.get(email) or (re.sub(r"[^a-z0-9_-]+", "-", org.lower()).strip("-")[:24] or "account")
        n, i = base, 2
        while n in st["accounts"]:
            n, i = f"{base}-{i}", i + 1
        return n
    if main_email and not any(a.get("main") for a in st["accounts"].values()):
        who = identity(MAIN_DIR)
        n = (names or {}).get(main_email) or pick_name(main_email, who["org"])
        adopt_main(st, n)
        done.append((n, main_email, "main (~/.claude)"))
    # claude-swap's files: credentials/.<kind>-<n>-<email>.<ext> (base64 JSON), configs/.<kind>-<n>-<email>.json
    pattern = re.compile(r"^\.?[a-z-]+?-(\d+)-(.+@.+?)\.[a-z]+$")
    configs = {}
    for f in os.listdir(conf_dir) if os.path.isdir(conf_dir) else []:
        m = pattern.match(f)
        if m:
            configs[m.group(2)] = os.path.join(conf_dir, f)
    for fname in sorted(os.listdir(creds_dir)):
        m = pattern.match(fname)
        email = m.group(2) if m else fname
        path = os.path.join(creds_dir, fname)
        if email == main_email:
            continue
        known = next((k for k, a in st["accounts"].items() if a.get("email") == email), None)
        if known and (st["accounts"][known].get("main") or identity(profile_dir(st, known))["signed_in"]):
            continue   # already here, signed in
        cred = None
        raw = open(path, "rb").read()
        for decode in (lambda b: json.loads(b), lambda b: json.loads(__import__("base64").b64decode(b))):
            try:
                cred = decode(raw)
                break
            except (ValueError, TypeError):
                continue
        if not isinstance(cred, dict) or "claudeAiOauth" not in cred:
            continue
        conf = {}
        cpath = configs.get(email)
        if cpath:
            try:
                conf = json.load(open(cpath))
            except (OSError, ValueError):
                conf = {}
        oa = conf.get("oauthAccount") if isinstance(conf, dict) else None
        org = (oa or {}).get("organizationName", "")
        if known:   # an account vesha has, whose login was lost: claude-swap still has one
            n, d = known, profile_dir(st, known)
            link_shared(d, config()["share_history"])
        else:
            n = (names or {}).get(email) or pick_name(email, org)
            d = new_profile(st, n)
        write_private(os.path.join(d, ".credentials.json"), cred)
        base_conf = {k: v for k, v in read_profile_json(MAIN_DIR).items()
                     if k in ("hasCompletedOnboarding", "lastOnboardingVersion", "theme", "editorMode", "autoUpdates")}
        base_conf["hasCompletedOnboarding"] = True
        if oa:
            base_conf["oauthAccount"] = oa
        with open(os.path.join(d, ".claude.json"), "w") as f:
            json.dump(base_conf, f, indent=2)
        os.chmod(os.path.join(d, ".claude.json"), 0o600)
        if known:
            st["accounts"][n].update(org=org or st["accounts"][n].get("org", ""), plan=identity(d)["plan"])
            done.append((n, email, "signed in again"))
        else:
            st["accounts"][n] = {"main": False, "email": email, "org": org, "plan": identity(d)["plan"],
                                 "added": int(time.time()), "paused": False}
            done.append((n, email, "own profile"))
    save(st)
    return done


# ===================================================================== shim
SHIM = """#!/bin/sh
# vesha-shim: runs Claude Code as the right account for this folder (vesha which).
# Remove with `vesha uninstall-shim`.
exec "{vesha}" exec-claude "$@"
"""


def install_shim(vesha_path):
    link = os.path.join(BIN, "claude")
    if os.path.exists(link) and not is_shim(link):
        raise VeshaError(f"{link} exists and isn't vesha's: move it away first")
    os.makedirs(BIN, exist_ok=True)
    with open(link, "w") as f:
        f.write(SHIM.format(vesha=vesha_path))
    os.chmod(link, 0o755)
    return link


def uninstall_shim():
    link = os.path.join(BIN, "claude")
    if is_shim(link):
        os.remove(link)
        return link
    return None


class SignIn:
    """Signs a new account in: Claude Code's own `claude auth login` for a
    fresh profile, run on a pseudo-terminal so vesha can show where it is,
    reopen or copy its link, and type in the code the sign-in page shows.
    You enter your email and the code Anthropic emails you on that page;
    vesha never sees a password or code beyond the one pasted here."""
    URL = re.compile(r"https://\S+/oauth/authorize\S+")
    ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][0-9A-B]")

    def __init__(self, st, name, email="", again=False):
        import pty
        self.name, self.email, self.again = name, email.strip(), again
        if again and name not in st["accounts"]:
            raise VeshaError(f"no account called {name}")
        claude = real_claude()   # before a folder is made for it
        self.dir = staging_dir(name) if again else new_profile(st, name)
        self.raw, self.url, self.code_sent, self.exit = b"", None, False, None
        self.started = time.time()
        args = [claude, "auth", "login", "--claudeai"] + (["--email", self.email] if self.email else [])
        pid, fd = pty.fork()
        if pid == 0:   # the child: Claude Code's sign-in, in the new profile
            os.environ["CLAUDE_CONFIG_DIR"] = self.dir
            try:
                os.execv(args[0], args)
            finally:
                os._exit(127)
        self.pid, self.fd = pid, fd
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            try:
                b = os.read(self.fd, 4096)
            except OSError:
                break
            if not b:
                break
            self.raw += b
            if not self.url:
                m = self.URL.search(self.text())
                self.url = m.group(0) if m else None
        try:
            _, status = os.waitpid(self.pid, 0)
            self.exit = os.waitstatus_to_exitcode(status)
        except ChildProcessError:
            self.exit = 1

    def text(self):
        return self.ANSI.sub("", self.raw.decode(errors="ignore")).replace("\r", "")

    def last_line(self):
        lines = [x.strip() for x in self.text().splitlines() if x.strip() and "oauth/authorize" not in x]
        return lines[-1] if lines else ""

    @property
    def done(self):
        return self.exit is not None

    def send_code(self, code):
        os.write(self.fd, code.strip().encode() + b"\r")
        self.code_sent = True

    def cancel(self):
        if not self.done:
            for sig in (15, 9):   # gone for sure first: it may be writing the login
                try:
                    os.kill(self.pid, sig)
                except OSError:
                    pass
                end = time.time() + 1
                while not self.done and time.time() < end:
                    time.sleep(0.02)
                if self.done:
                    break
        shutil.rmtree(self.dir, ignore_errors=True)

    def finish(self, st):
        """Registers the account once the sign-in has ended; raises (and removes
        the half-made profile) if it didn't work or picked an existing account.
        Signing in again, it installs the new login (install_login)."""
        if self.again:
            return install_login(st, self.name, self.dir)
        try:
            return register(st, self.name, self.dir)
        except VeshaError:
            if self.name not in st["accounts"]:
                shutil.rmtree(self.dir, ignore_errors=True)
            raise

