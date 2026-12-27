"""vesha's decisions, without the network or real accounts."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vesha import core, watch

CONF = dict(core.DEFAULTS)


def st(default="work", **accounts):
    accounts = accounts or {"work": False, "personal": False}
    return {"default": default, "folders": {}, "accounts": {n: {"paused": p} for n, p in accounts.items()}}


def use(**pcts):
    return {n: {"five_hour": {"pct": h, "resets_at": "2099-01-01T00:00:00Z"}, "seven_day": {"pct": w, "resets_at": None}}
            for n, (h, w) in pcts.items()}


# these accounts exist by name only: all of them are signed in
signed_in = mock.patch.object(core, "read_credentials", lambda d: {"claudeAiOauth": {"refreshToken": d}})


@signed_in
class AutoSwitch(unittest.TestCase):
    def setUp(self):
        self.p = mock.patch.object(core, "config", lambda: CONF)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_switches_at_the_limit_to_the_roomiest(self):
        s = st(work=False, personal=False, client=False)
        u = use(work=(99, 40), personal=(30, 90), client=(50, 10))
        self.assertEqual(watch.decide(s, u, CONF, {}), ("switch", "client"))

    def test_says_where_it_would_go_next(self):
        # The same pick as the switch itself, before any limit is reached.
        s = st(work=False, personal=False, client=False)
        self.assertEqual(core.auto_next(s, use(work=(30, 40), personal=(30, 90), client=(50, 10))), ("client", None))
        # Never a paused one; nowhere when every other is paused.
        s = st(work=False, personal=True, client=False)
        self.assertEqual(core.auto_next(s, use(work=(30, 40), personal=(0, 0), client=(60, 0))), ("client", None))
        self.assertIsNone(core.auto_next(st(work=False, personal=True), use(work=(30, 40), personal=(0, 0))))
        # Every other near its limit: the one whose limit resets first, and when.
        nxt = core.auto_next(st(), use(work=(30, 40), personal=(99, 10)))
        self.assertEqual(nxt[0], "personal")
        self.assertGreater(nxt[1], time.time())

    def test_weekly_limit_counts(self):
        u = use(work=(10, 99), personal=(20, 20))
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("switch", "personal"))

    def test_never_picks_paused_or_full(self):
        s = st(work=False, personal=True, client=False)
        u = use(work=(100, 10), personal=(0, 0), client=(99, 0))
        self.assertEqual(watch.decide(s, u, CONF, {}), ("full", None))

    def test_auto_off_only_tells(self):
        conf = dict(CONF, auto=False)
        u = use(work=(100, 10), personal=(5, 5))
        self.assertEqual(watch.decide(st(), u, conf, {}), ("full", "personal"))

    def test_warns_once_per_window(self):
        warned = {}
        u = use(work=(88, 10), personal=(5, 5))
        self.assertEqual(watch.decide(st(), u, CONF, warned), ("warn", "personal"))
        self.assertEqual(watch.decide(st(), u, CONF, warned), ("ok", None))

    def test_same_window_despite_jittery_reset_times(self):
        # the API's resets_at differs in its microseconds on every fetch
        warned = {}
        u = use(work=(90, 10), personal=(100, 5))
        u["work"]["five_hour"]["resets_at"] = "2099-01-01T14:20:00.469341+00:00"
        self.assertEqual(watch.decide(st(), u, CONF, warned), ("warn", None))
        u = use(work=(94, 10), personal=(100, 5))
        u["work"]["five_hour"]["resets_at"] = "2099-01-01T14:19:59.912907+00:00"
        u["personal"]["five_hour"]["resets_at"] = "2099-01-02T00:00:00Z"   # frees up after work
        self.assertEqual(watch.decide(st(), u, CONF, warned), ("ok", None))
        u["work"]["five_hour"]["pct"] = 99   # reaching the limit is still said, once
        self.assertEqual(watch.decide(st(), u, CONF, warned), ("full", None))
        self.assertEqual(watch.decide(st(), u, CONF, warned), ("ok", None))

    def test_quiet_below_warning(self):
        self.assertEqual(watch.decide(st(), use(work=(40, 40), personal=(5, 5)), CONF, {}), ("ok", None))

    def test_last_known_numbers_still_switch(self):
        # the usage endpoint said 429: the last 100% hasn't reset, so it's still true
        u = use(work=(100, 10), personal=(5, 5))
        u["work"]["stale"] = "asked too often"
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("switch", "personal"))

    def test_a_window_that_has_reset_counts_as_empty(self):
        u = use(work=(100, 10), personal=(5, 5))
        u["work"]["five_hour"]["resets_at"] = "2000-01-01T00:00:00Z"
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("ok", None))
        u = use(work=(99, 10), personal=(100, 5))
        u["personal"]["five_hour"]["resets_at"] = "2000-01-01T00:00:00Z"   # full once, reset since
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("switch", "personal"))

    def test_near_the_limit_is_enough(self):
        self.assertEqual(watch.decide(st(), use(work=(95, 10), personal=(5, 5)), CONF, {}), ("switch", "personal"))

    def test_fresh_numbers_win_a_tie(self):
        s = st(work=False, personal=False, client=False)
        u = use(work=(99, 10), personal=(20, 20), client=(20, 20))
        u["client"]["stale"] = "offline"
        self.assertEqual(watch.decide(s, u, CONF, {}), ("switch", "personal"))


def resets(u, name, window, iso):
    u[name][window]["resets_at"] = iso
    return u


@signed_in
class EveryAccountFull(unittest.TestCase):
    """Every account at its limit: be on the one whose limit resets first."""
    def setUp(self):
        self.p = mock.patch.object(core, "config", lambda: CONF)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_switches_to_the_one_resetting_first(self):
        s = st(work=False, personal=False, client=False)
        u = use(work=(100, 10), personal=(100, 10), client=(99, 10))
        resets(u, "work", "five_hour", "2099-01-01T20:00:00Z")
        resets(u, "personal", "five_hour", "2099-01-01T18:00:00Z")
        resets(u, "client", "five_hour", "2099-01-01T17:00:00Z")
        warned = {}
        self.assertEqual(watch.decide(s, u, CONF, warned), ("switch_first", "client"))
        self.assertEqual(warned["work"][0], "full")   # no separate "reached its limit" for work

    def test_stays_when_it_resets_first_itself(self):
        u = use(work=(100, 10), personal=(100, 10))
        resets(u, "work", "five_hour", "2099-01-01T17:00:00Z")
        resets(u, "personal", "five_hour", "2099-01-01T18:00:00Z")
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("full", None))

    def test_no_flipping_on_nearly_equal_resets(self):
        u = use(work=(100, 10), personal=(100, 10))
        resets(u, "work", "five_hour", "2099-01-01T17:00:30Z")
        resets(u, "personal", "five_hour", "2099-01-01T17:00:00Z")
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("full", None))
        s = st("personal")   # and back from the other side
        self.assertEqual(watch.decide(s, u, CONF, {}), ("full", None))

    def test_a_full_week_waits_for_the_week(self):
        # personal's 5 hours reset soon, but its week is full for days
        u = use(work=(100, 10), personal=(100, 100))
        resets(u, "work", "five_hour", "2099-01-01T20:00:00Z")
        resets(u, "personal", "five_hour", "2099-01-01T17:00:00Z")
        resets(u, "personal", "seven_day", "2099-01-05T00:00:00Z")
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("full", None))
        # and the other way round: work's week is full, personal's 5 hours free first
        u = use(work=(10, 100), personal=(100, 10))
        resets(u, "work", "seven_day", "2099-01-05T00:00:00Z")
        resets(u, "personal", "five_hour", "2099-01-01T17:00:00Z")
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("switch_first", "personal"))

    def test_unknown_reset_never_wins(self):
        u = use(work=(100, 10), personal=(100, 10))
        resets(u, "personal", "five_hour", None)
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("full", None))
        # but an active account whose reset is unknown gives way to one that is known
        u = use(work=(100, 10), personal=(100, 10))
        resets(u, "work", "five_hour", None)
        self.assertEqual(watch.decide(st(), u, CONF, {}), ("switch_first", "personal"))

    def test_paused_and_unknown_accounts_are_skipped(self):
        s = st(work=False, personal=True, client=False)
        u = use(work=(100, 10), personal=(100, 10))
        resets(u, "work", "five_hour", "2099-01-01T20:00:00Z")
        resets(u, "personal", "five_hour", "2099-01-01T17:00:00Z")
        u["client"] = core.VeshaError("login expired")
        self.assertEqual(watch.decide(s, u, CONF, {}), ("full", None))

    def test_auto_off_only_tells(self):
        conf = dict(CONF, auto=False)
        u = use(work=(100, 10), personal=(100, 10))
        resets(u, "work", "five_hour", "2099-01-01T20:00:00Z")
        resets(u, "personal", "five_hour", "2099-01-01T17:00:00Z")
        self.assertEqual(watch.decide(st(), u, conf, {}), ("full", None))

    def test_after_the_switch_it_settles(self):
        # now on client, which resets first: no switch back, no second notification
        s = st("client", work=False, client=False)
        u = use(work=(100, 10), client=(100, 10))
        resets(u, "work", "five_hour", "2099-01-01T20:00:00Z")
        resets(u, "client", "five_hour", "2099-01-01T17:00:00Z")
        warned = {"client": ("full", watch.limit_key(u["client"]))}
        self.assertEqual(watch.decide(s, u, CONF, warned), ("ok", None))

    def test_one_with_room_beats_one_resetting_first(self):
        s = st(work=False, personal=False, client=False)
        u = use(work=(100, 10), personal=(100, 10), client=(60, 10))
        resets(u, "personal", "five_hour", "2099-01-01T00:01:00Z")
        self.assertEqual(watch.decide(s, u, CONF, {}), ("switch", "client"))

    def test_free_at(self):
        now = core._epoch("2099-01-01T00:00:00Z")
        u = use(a=(100, 100))["a"]
        u["five_hour"]["resets_at"] = "2099-01-01T05:00:00Z"
        u["seven_day"]["resets_at"] = "2099-01-03T00:00:00Z"
        self.assertEqual(core.free_at(u, 95, now), core._epoch("2099-01-03T00:00:00Z"))
        self.assertEqual(core.free_at(use(a=(5, 5))["a"], 95, now), now)
        self.assertIsNone(core.free_at({}, 95, now))

    def test_wakes_at_the_first_reset(self):
        now = core._epoch("2099-01-01T00:00:00Z")
        u = use(work=(100, 10), personal=(100, 10))
        resets(u, "work", "five_hour", "2099-01-01T00:10:00Z")
        resets(u, "personal", "five_hour", "2099-01-01T00:03:00Z")
        self.assertEqual(watch.until_free(st(), u, CONF, now), 185)
        s = st(work=False, personal=True)   # a paused account's reset doesn't matter
        self.assertEqual(watch.until_free(s, u, CONF, now), 605)


@signed_in
class NextAccount(unittest.TestCase):
    def test_skips_paused_and_wraps(self):
        s = st("yash", ritesh=False, yash=False, rahul=True)
        self.assertEqual(core.next_account(s), "ritesh")
        s = st("ritesh", ritesh=False, yash=False, rahul=True)
        self.assertEqual(core.next_account(s), "yash")
        self.assertIsNone(core.next_account(st("yash", yash=False, rahul=True)))


class Live(unittest.TestCase):
    """The status line feed and the shared cache, in a throwaway home."""
    def setUp(self):
        self.root = tempfile.mkdtemp()
        cache, data, main = (os.path.join(self.root, x) for x in ("cache", "state", ".claude"))
        os.makedirs(main)
        self.patches = [mock.patch.multiple(core, CACHE=cache, LIVE=os.path.join(cache, "live.json"), DATA=data,
                                            STATE=os.path.join(data, "accounts.json"), PROFILES=os.path.join(data, "profiles"),
                                            MAIN_DIR=main, SETTINGS=os.path.join(main, "settings.json"),
                                            INNER=os.path.join(data, "statusline.json"), LEGACY=os.path.join(self.root, "x")),
                        mock.patch.object(core, "config", lambda: CONF)]
        for p in self.patches:
            p.start()
        core.save({"default": "work", "folders": {}, "accounts": {"work": {"main": True}, "personal": {"plan": "Pro"}}})

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def line(self, h, w, wk_reset=4102444800, sid="s1"):
        return {"session_id": sid, "rate_limits": {"five_hour": {"used_percentage": h, "resets_at": 4102444800},
                                                   "seven_day": {"used_percentage": w, "resets_at": wk_reset}}}

    def test_records_the_active_accounts_limits(self):
        self.assertEqual(core.feed(self.line(42.4, 10), env={})[0], "work")
        self.assertEqual(core._cache()["work"]["usage"]["five_hour"]["pct"], 42)
        self.assertEqual(core.feed({"session_id": "s1"}, env={}), None)   # no limits yet: nothing

    def test_a_profile_session_is_its_own_account(self):
        env = {"CLAUDE_CONFIG_DIR": os.path.join(core.PROFILES, "personal")}
        self.assertEqual(core.feed(self.line(7, 7), env=env)[0], "personal")

    def test_old_numbers_after_a_switch_are_ignored(self):
        core.feed(self.line(99, 10), env={})
        s = core.load()
        s["accounts"]["work"]["main"], s["accounts"]["personal"]["main"] = False, True
        s["default"], s["switched_at"] = "personal", time.time() + 1
        core.save(s)
        self.assertIsNone(core.feed(self.line(99, 10), env={}))   # same session, nothing new yet
        self.assertEqual(core.feed(self.line(3, 20), env={})[0], "personal")   # its next reply

    def test_another_accounts_week_is_ignored(self):
        core._update_cache({"work": {"usage": {"seven_day": {"pct": 99, "resets_at": core._iso(4102444800)}}, "at": 1},
                            "personal": {"usage": {"seven_day": {"pct": 5, "resets_at": core._iso(4102000000)}}, "at": 1}})
        s = core.load()
        s["accounts"]["work"]["main"], s["accounts"]["personal"]["main"] = False, True
        s["default"] = "personal"
        core.save(s)
        self.assertIsNone(core.feed(self.line(99, 99, sid="new"), env={}))
        self.assertEqual(core.feed(self.line(1, 5, wk_reset=4102000000, sid="new"), env={})[0], "personal")

    def test_cache_writers_keep_the_newest(self):
        core._update_cache({"work": {"usage": {"x": 1}, "at": 200}})
        core._update_cache({"work": {"usage": {"x": 0}, "at": 100}, "personal": {"usage": {}, "at": 5}})
        c = core._cache()
        self.assertEqual(c["work"]["usage"], {"x": 1})
        self.assertIn("personal", c)

    def test_a_429_backs_off_instead_of_asking_again(self):
        core._update_cache({"work": {"usage": {"five_hour": {"pct": 100, "resets_at": None}}, "at": 1}})
        calls = []

        def limited(d):
            calls.append(d)
            raise core.RateLimited("asked too often")
        with mock.patch.object(core, "fetch_usage", limited):
            u = core.usage(core.load(), ["work"], fresh=True)["work"]
            self.assertEqual(u["five_hour"]["pct"], 100)
            self.assertTrue(u["stale"])
            core.usage(core.load(), ["work"], fresh=True)
        self.assertEqual(len(calls), 1)
        self.assertGreater(core._cache()["work"]["retry_at"], time.time() + 30)

    def test_status_line_install_keeps_and_restores_the_old_one(self):
        with open(core.SETTINGS, "w") as f:
            f.write('{"model": "x", "statusLine": {"type": "command", "command": "echo hi; date | cat", "padding": 0}}')
        core.install_statusline("/usr/bin/python3 -I /x/vesha")
        core.install_statusline("/usr/bin/python3 -I /x/vesha")   # twice: still wraps the original
        self.assertTrue(core.statusline_installed())
        self.assertEqual(core.statusline_inner(), "echo hi; date | cat")
        core.uninstall_statusline()
        import json
        with open(core.SETTINGS) as f:
            self.assertEqual(json.load(f), {"model": "x", "statusLine": {"type": "command", "command": "echo hi; date | cat",
                                                                         "padding": 0}})


class Resolve(unittest.TestCase):
    def test_terminal_then_folder_then_default(self):
        d = tempfile.mkdtemp()
        sub = os.path.join(d, "a", "b")
        os.makedirs(sub)
        s = {"default": "work", "accounts": {"work": {}, "personal": {}}, "folders": {d: "personal"}}
        self.assertEqual(core.resolve(s, sub, {})[0], "personal")
        self.assertEqual(core.resolve(s, "/", {})[0], "work")
        self.assertEqual(core.resolve(s, sub, {"VESHA_ACCOUNT": "work"}), ("work", "this terminal"))

    def test_nearest_folder_wins(self):
        d = tempfile.mkdtemp()
        inner = os.path.join(d, "inner")
        os.makedirs(inner)
        s = {"default": "x", "accounts": {"x": {}, "outer": {}, "in": {}}, "folders": {d: "outer", inner: "in"}}
        self.assertEqual(core.resolve(s, inner, {})[0], "in")


class Misc(unittest.TestCase):
    def test_names(self):
        for bad in ("Work", "", "a b", "-x", "x" * 40):
            with self.assertRaises(core.VeshaError):
                core.check_name(bad)
        self.assertEqual(core.check_name("client-x"), "client-x")

    def test_resets_in(self):
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3 * 3600 + 120))
        self.assertTrue(core.resets_in(iso)[0].startswith("3h"))


class WaybarOnce(unittest.TestCase):
    """`vesha waybar --sources` names the files the line comes from, and
    `--once` answers from the cache without loading the network code."""

    def run_vesha(self, *args, code=""):
        import json
        import subprocess
        home = tempfile.mkdtemp()
        env = {"HOME": home, "PATH": os.environ.get("PATH", "/usr/bin"), "XDG_STATE_HOME": os.path.join(home, "s"),
               "XDG_CACHE_HOME": os.path.join(home, "c"), "XDG_CONFIG_HOME": os.path.join(home, "f")}
        os.makedirs(os.path.join(home, "s", "vesha"))
        os.makedirs(os.path.join(home, "c", "vesha"))
        with open(os.path.join(home, "s", "vesha", "accounts.json"), "w") as f:
            json.dump({"default": "work", "folders": {}, "accounts": {"work": {"email": "work@example.com"},
                                                                       "personal": {"email": "me@example.com"}}}, f)
        now = time.time()
        with open(os.path.join(home, "c", "vesha", "usage.json"), "w") as f:
            json.dump({n: {"at": now, "usage": u} for n, u in use(work=(42, 10), personal=(5, 1)).items()}, f)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script = f"import sys; sys.path.insert(0, {root!r}); from vesha.cli import main; main({list(args)!r})" + code
        r = subprocess.run([sys.executable, "-I", "-c", script], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return home, r.stdout.splitlines()

    def test_sources(self):
        home, out = self.run_vesha("waybar", "--sources")
        self.assertEqual(out, [os.path.join(home, "s", "vesha", "accounts.json"),
                               os.path.join(home, "c", "vesha", "usage.json"),
                               os.path.join(home, "f", "vesha", "config.toml")])

    def test_auto_and_map_as_json(self):
        """What ekatva's phone reads: the auto switch and the folder rules, as JSON."""
        import json
        _, out = self.run_vesha("auto", "--json")
        line = json.loads(out[0])
        self.assertEqual((line["auto"], line["switch_at"]), (True, 95))
        self.assertIn("watcher", line)
        _, out = self.run_vesha("map", "--json")
        self.assertEqual(json.loads(out[0]), [])

    def test_once_from_the_cache(self):
        import json
        _, out = self.run_vesha("waybar", "--once", code="; print('urllib.request' in sys.modules)")
        line = json.loads(out[0])
        self.assertEqual((line["text"], line["class"]), ("work 42%", "ok"))
        self.assertEqual(out[1], "False")


class Migrate(unittest.TestCase):
    def paths(self, root):
        new = os.path.join(root, "state", "vesha")
        return mock.patch.multiple(core, LEGACY=os.path.join(root, "share", "vesha"), DATA=new,
                                   STATE=os.path.join(new, "accounts.json"), PROFILES=os.path.join(new, "profiles"))

    def legacy(self, root):
        old = os.path.join(root, "share", "vesha")
        os.makedirs(os.path.join(old, "profiles", "work"))
        with open(os.path.join(old, "accounts.json"), "w") as f:
            f.write('{"accounts": {"work": {}}, "default": "work", "folders": {}}')
        return old

    def test_moves_accounts_and_profiles_out_of_the_install_folder(self):
        root = tempfile.mkdtemp()
        old = self.legacy(root)
        with self.paths(root), mock.patch.object(core, "running_profiles", lambda: {}):
            self.assertEqual(core.load()["default"], "work")
            self.assertTrue(os.path.isdir(os.path.join(core.PROFILES, "work")))
        self.assertFalse(os.path.exists(old))

    def test_never_from_a_checkout_or_under_a_running_session(self):
        root = tempfile.mkdtemp()
        old = self.legacy(root)
        busy = {os.path.join(old, "profiles", "work"): 1}
        with self.paths(root), mock.patch.object(core, "running_profiles", lambda: busy):
            self.assertEqual(core.load()["accounts"], {})
        os.makedirs(os.path.join(old, ".git"))
        with self.paths(root), mock.patch.object(core, "running_profiles", lambda: {}):
            self.assertEqual(core.load()["accounts"], {})
        self.assertTrue(os.path.exists(os.path.join(old, "accounts.json")))


class Repair(unittest.TestCase):
    def test_main_overwritten_with_another_accounts_login(self):
        root = tempfile.mkdtemp()
        main, prof = os.path.join(root, ".claude"), os.path.join(root, "state", "profiles")
        who = {main: ("w@acme.dev", "Acme"), os.path.join(prof, "work"): ("w@acme.dev", "Acme")}
        os.makedirs(os.path.join(prof, "work"))
        s = {"default": "personal", "folders": {}, "accounts": {
            "personal": {"main": True, "email": "p@example.com", "org": "P"},
            "work": {"main": False, "email": "w@acme.dev", "org": "Acme"}}}

        def ident(d):
            e, o = who.get(d, ("", ""))
            return {"email": e, "org": o, "plan": "Team", "signed_in": bool(e)}
        with mock.patch.multiple(core, MAIN_DIR=main, PROFILES=prof, DATA=os.path.join(root, "state"),
                                 CACHE=os.path.join(root, "cache"), identity=ident):
            plan = core.repair_plan(s)
            self.assertEqual(len(plan), 1)
            plan[0][1](s)
        self.assertTrue(s["accounts"]["work"]["main"])
        self.assertFalse(s["accounts"]["personal"]["main"])
        self.assertEqual(s["default"], "work")
        self.assertFalse(os.path.exists(os.path.join(prof, "work")))   # moved to trash, not deleted
        self.assertEqual(len(os.listdir(os.path.join(root, "state", "trash"))), 1)


class Activate(unittest.TestCase):
    """Switching moves logins: the target's into ~/.claude, the old one out."""

    def setUp(self):
        import json
        self.json = json
        self.root = tempfile.mkdtemp()
        self.main = os.path.join(self.root, ".claude")
        self.main_json = os.path.join(self.root, ".claude.json")
        self.prof = os.path.join(self.root, "state", "profiles")
        os.makedirs(self.main)
        os.makedirs(os.path.join(self.prof, "b"))
        self.write(os.path.join(self.main, ".credentials.json"), {"claudeAiOauth": {"refreshToken": "rt-a", "expiresAt": 0}})
        self.write(self.main_json, {"oauthAccount": {"emailAddress": "a@x"}, "projects": {"keep": 1}})
        self.write(os.path.join(self.prof, "b", ".credentials.json"), {"claudeAiOauth": {"refreshToken": "rt-b"}})
        self.write(os.path.join(self.prof, "b", ".claude.json"), {"oauthAccount": {"emailAddress": "b@x"}})
        self.st = {"default": "a", "folders": {}, "accounts": {"a": {"main": True}, "b": {"main": False}}}
        self.patch = mock.patch.multiple(core, MAIN_DIR=self.main, MAIN_JSON=self.main_json, PROFILES=self.prof,
                                         DATA=os.path.join(self.root, "state"), STATE=os.path.join(self.root, "state", "a.json"),
                                         running_profiles=lambda: {})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def write(self, path, data):
        with open(path, "w") as f:
            self.json.dump(data, f)

    def read(self, path):
        with open(path) as f:
            return self.json.load(f)

    def test_moves_logins_never_copies(self):
        with mock.patch.object(core.time, "sleep", lambda s: None):
            old = core.activate(self.st, "b")
        self.assertEqual(old, "a")
        self.assertEqual(self.read(os.path.join(self.main, ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-b")
        self.assertEqual(self.read(os.path.join(self.prof, "a", ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-a")
        self.assertFalse(os.path.exists(os.path.join(self.prof, "b")))           # b's login lives only in ~/.claude now
        self.assertEqual(self.read(self.main_json)["oauthAccount"]["emailAddress"], "b@x")
        self.assertEqual(self.read(self.main_json)["projects"], {"keep": 1})     # the rest of ~/.claude.json stays
        self.assertEqual(self.read(os.path.join(self.prof, "a", ".claude.json"))["oauthAccount"]["emailAddress"], "a@x")
        self.assertTrue(self.st["accounts"]["b"]["main"] and not self.st["accounts"]["a"]["main"])
        self.assertEqual(self.st["default"], "b")

    def test_refuses_while_the_target_profile_is_in_use(self):
        busy = {os.path.realpath(os.path.join(self.prof, "b")): 1}
        with mock.patch.object(core, "running_profiles", lambda: busy):
            with self.assertRaises(core.VeshaError):
                core.activate(self.st, "b")
        self.assertTrue(os.path.exists(os.path.join(self.prof, "b", ".credentials.json")))   # nothing moved

    def test_a_renewal_during_the_swap_is_kept(self):
        def renew(_s):   # Claude renews the old login into ~/.claude right after the swap
            self.write(os.path.join(self.main, ".credentials.json"), {"claudeAiOauth": {"refreshToken": "rt-a2"}})
        with mock.patch.object(core.time, "sleep", renew):
            core.activate(self.st, "b")
        self.assertEqual(self.read(os.path.join(self.main, ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-b")
        self.assertEqual(self.read(os.path.join(self.prof, "a", ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-a2")


    def test_removing_the_account_in_main_moves_the_next_unpaused_one_in(self):
        os.makedirs(os.path.join(self.prof, "c"))
        self.write(os.path.join(self.prof, "c", ".credentials.json"), {"claudeAiOauth": {"refreshToken": "rt-c"}})
        self.st["accounts"] = {"a": {"main": True}, "b": {"main": False, "paused": True}, "c": {"main": False}}
        succ, what = core.remove_plan(self.st, "a")
        self.assertEqual(succ, "c")   # b is paused: skipped
        with mock.patch.object(core.time, "sleep", lambda s: None):
            core.remove(self.st, "a")
        self.assertEqual(self.read(os.path.join(self.main, ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-c")
        self.assertEqual(self.read(self.main_json)["projects"], {"keep": 1})
        self.assertFalse(os.path.exists(os.path.join(self.prof, "a")))   # a's login is gone, not left in a profile
        self.assertEqual(set(self.st["accounts"]), {"b", "c"})
        self.assertTrue(self.st["accounts"]["c"]["main"])
        self.assertEqual(self.st["default"], "c")

    def test_removing_the_account_in_main_with_no_one_to_take_over_signs_main_out(self):
        self.st["accounts"]["b"]["paused"] = True
        succ, what = core.remove_plan(self.st, "a")
        self.assertIsNone(succ)
        self.assertIn("signed out", what[0])
        with mock.patch.object(core.time, "sleep", lambda s: None):
            core.remove(self.st, "a")
        self.assertFalse(os.path.exists(os.path.join(self.main, ".credentials.json")))
        self.assertNotIn("oauthAccount", self.read(self.main_json))
        self.assertEqual(self.read(self.main_json)["projects"], {"keep": 1})   # the rest of ~/.claude.json stays
        self.assertTrue(os.path.exists(os.path.join(self.prof, "b", ".credentials.json")))   # the paused one is untouched
        self.assertEqual(list(self.st["accounts"]), ["b"])
        self.assertIsNone(self.st["default"])
        # nothing in ~/.claude, so a later switch just moves b in
        with mock.patch.object(core.time, "sleep", lambda s: None):
            core.activate(self.st, "b")
        self.assertEqual(self.read(os.path.join(self.main, ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-b")

    def test_removing_the_account_in_main_refuses_while_its_successor_is_in_use(self):
        busy = {os.path.realpath(os.path.join(self.prof, "b")): 1}
        with mock.patch.object(core, "running_profiles", lambda: busy):
            with self.assertRaises(core.VeshaError):
                core.remove(self.st, "a")
        self.assertIn("a", self.st["accounts"])   # nothing changed
        self.assertEqual(self.read(os.path.join(self.main, ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-a")

    def test_removing_another_account_deletes_only_its_profile(self):
        core.remove(self.st, "b")
        self.assertFalse(os.path.exists(os.path.join(self.prof, "b")))
        self.assertEqual(self.read(os.path.join(self.main, ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-a")
        self.assertEqual(self.st["default"], "a")


class Relogin(unittest.TestCase):
    """Signing in again: logins that are due, and a new login swapped in only when it's the same account."""

    def setUp(self):
        import json
        self.json = json
        self.root = tempfile.mkdtemp()
        self.main = os.path.join(self.root, ".claude")
        self.main_json = os.path.join(self.root, ".claude.json")
        self.prof = os.path.join(self.root, "state", "profiles")
        os.makedirs(self.main)
        os.makedirs(os.path.join(self.prof, "b"))
        day = 86400 * 1000
        now = time.time() * 1000
        self.write(os.path.join(self.main, ".credentials.json"),
                   {"claudeAiOauth": {"refreshToken": "rt-a", "refreshTokenExpiresAt": now + 30 * day}})
        self.write(self.main_json, {"oauthAccount": {"emailAddress": "a@example.com", "organizationName": "A"}, "projects": {"k": 1}})
        self.write(os.path.join(self.prof, "b", ".credentials.json"),
                   {"claudeAiOauth": {"refreshToken": "rt-b", "refreshTokenExpiresAt": now + 2 * day}})
        self.write(os.path.join(self.prof, "b", ".claude.json"),
                   {"oauthAccount": {"emailAddress": "b@example.com", "organizationName": "B"}})
        self.st = {"default": "a", "folders": {}, "accounts": {
            "a": {"main": True, "email": "a@example.com", "org": "A"},
            "b": {"main": False, "email": "b@example.com", "org": "B"},
            "c": {"main": False, "email": "c@example.com", "org": "C"}}}   # c: signed out, no profile
        self.patch = mock.patch.multiple(core, MAIN_DIR=self.main, MAIN_JSON=self.main_json, PROFILES=self.prof,
                                         DATA=os.path.join(self.root, "state"), STATE=os.path.join(self.root, "state", "a.json"),
                                         running_profiles=lambda: {}, config=lambda: dict(core.DEFAULTS))
        self.patch.start()
        self.sleep = mock.patch.object(core.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()
        self.patch.stop()

    def write(self, path, data):
        with open(path, "w") as f:
            self.json.dump(data, f)

    def read(self, path):
        with open(path) as f:
            return self.json.load(f)

    def staged(self, email, org, rt="rt-new"):
        d = core.staging_dir("x")
        self.write(os.path.join(d, ".credentials.json"), {"claudeAiOauth": {"refreshToken": rt, "refreshTokenExpiresAt": 1}})
        self.write(os.path.join(d, ".claude.json"), {"oauthAccount": {"emailAddress": email, "organizationName": org}})
        return d

    def test_due_logins_most_urgent_first(self):
        due = core.needs_login(self.st)
        self.assertEqual([(n, s) for n, s, _ in due], [("c", "signed_out"), ("b", "expiring")])
        self.assertEqual(core.login_state(self.st, "a")[0], "ok")
        self.assertEqual(core.days_left(2 * 86400 + 5), "2 days")
        self.assertEqual(core.days_left(3600 * 5), "5 hours")
        self.assertEqual(core.days_left(-1), "expired")

    def test_the_same_account_replaces_the_old_login(self):
        d = self.staged("b@example.com", "B")
        core.install_login(self.st, "b", d)
        self.assertEqual(self.read(os.path.join(self.prof, "b", ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-new")
        self.assertFalse(os.path.exists(d))

    def test_the_account_in_main_is_renewed_in_place(self):
        core.install_login(self.st, "a", self.staged("a@example.com", "A"))
        self.assertEqual(self.read(os.path.join(self.main, ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-new")
        self.assertEqual(self.read(self.main_json)["projects"], {"k": 1})   # the rest of ~/.claude.json stays
        self.assertFalse(os.path.exists(os.path.join(self.prof, "a")))

    def test_the_wrong_account_keeps_the_old_login(self):
        d = self.staged("a@example.com", "A")
        with self.assertRaises(core.VeshaError):
            core.install_login(self.st, "b", d)
        self.assertEqual(self.read(os.path.join(self.prof, "b", ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-b")
        self.assertFalse(os.path.exists(d))

    def test_an_unfinished_sign_in_keeps_the_old_login(self):
        d = core.staging_dir("b")
        with self.assertRaises(core.VeshaError):
            core.install_login(self.st, "b", d)
        self.assertEqual(self.read(os.path.join(self.prof, "b", ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-b")

    def test_a_signed_out_account_gets_a_profile(self):
        core.install_login(self.st, "c", self.staged("c@example.com", "C"))
        self.assertEqual(core.login_state(self.st, "c")[0], "signed_out")   # the staged login's end date is in the past
        self.assertEqual(self.read(os.path.join(self.prof, "c", ".credentials.json"))["claudeAiOauth"]["refreshToken"], "rt-new")

    def test_the_watcher_says_it_once_per_step(self):
        warned = {}
        self.assertEqual(len(watch.login_notices(self.st, warned)), 1)   # b, 2 days left
        self.assertEqual(watch.login_notices(self.st, warned), [])
        later = time.time() + 1.5 * 86400   # now under a day: said once more
        self.assertEqual(len(watch.login_notices(self.st, warned, now=later)), 1)
        self.assertEqual(watch.login_notices(self.st, warned, now=later), [])

class ResetLabels(unittest.TestCase):
    def iso(self, days, hour=9):
        from datetime import datetime, timedelta
        d = (datetime.now().astimezone() + timedelta(days=days)).replace(hour=hour, minute=40, second=0, microsecond=0)
        return d.isoformat()

    def test_today_tomorrow_weekday_date(self):
        from datetime import datetime, timedelta
        self.assertEqual(core.resets_in(self.iso(0, 23))[1], "today 11:40 PM")
        self.assertEqual(core.resets_in(self.iso(1))[1], "tomorrow 9:40 AM")
        wd = (datetime.now() + timedelta(days=3)).strftime("%a")
        self.assertEqual(core.resets_in(self.iso(3))[1], f"{wd} 9:40 AM")
        self.assertRegex(core.resets_in(self.iso(10))[1], r"^[A-Z][a-z]{2} \d{1,2} 9:40 AM$")


class Cut(BaseException):
    """The power going out: nothing in vesha catches it."""


class NothingLost(unittest.TestCase):
    """Two accounts, two logins: whatever happens in between, or wherever it is cut off, both are still there."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.main, self.state = os.path.join(self.root, ".claude"), os.path.join(self.root, "state")
        self.prof = os.path.join(self.state, "profiles")
        self.main_json = os.path.join(self.root, ".claude.json")
        os.makedirs(self.main)
        self.login(self.main, "a", {"mcpOAuth": {"server": "kept"}})
        self.login(os.path.join(self.prof, "b"), "b")
        self.patches = [mock.patch.multiple(core, MAIN_DIR=self.main, MAIN_JSON=self.main_json, PROFILES=self.prof, DATA=self.state,
                                            STATE=os.path.join(self.state, "accounts.json"), LEGACY=os.path.join(self.root, "none"),
                                            CACHE=os.path.join(self.root, "cache"), running_profiles=lambda: {},
                                            config=lambda: dict(core.DEFAULTS)),
                        mock.patch.object(core.time, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()
        core.save({"default": "a", "folders": {}, "accounts": {
            "a": {"main": True, "email": "a@example.com", "org": "A"}, "b": {"main": False, "email": "b@example.com", "org": "B"}}})

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def login(self, d, who, more=None, rt=None):
        os.makedirs(d, exist_ok=True)
        core.write_private(os.path.join(d, ".credentials.json"),
                           {"claudeAiOauth": {"refreshToken": rt or f"rt-{who}", "expiresAt": 1,
                                              "refreshTokenExpiresAt": self.ends(rt or who)},
                            **(more or {})})
        core.write_private(self.main_json if d == self.main else os.path.join(d, ".claude.json"),
                           {"oauthAccount": {"emailAddress": f"{who}@example.com", "organizationName": who.upper()}})

    @staticmethod
    def ends(login):   # each login ends at its own time, far off
        return 4102444800000 + sum(map(ord, login)) * 60000

    def renew(self, d):
        """Claude renews the login it finds there: other tokens, the same end."""
        c = core.read_credentials(d)
        if c:
            o = c["claudeAiOauth"]
            o.update(refreshToken=o["refreshToken"] + "+", expiresAt=o["expiresAt"] + 1,
                     refreshTokenExpiresAt=o["refreshTokenExpiresAt"] - 400)   # worked out again, a little off
            core.write_private(os.path.join(d, ".credentials.json"), c)

    def staged(self, who):
        d = core.staging_dir(who)
        self.login(d, who, rt=f"new-{who}")
        return d

    def where(self):
        """{account: its refresh token}, read the way a claude would."""
        st = core.load()
        return {n: core._refresh_token(os.path.join(core.profile_dir(st, n), ".credentials.json")) for n in st["accounts"]}

    def sane(self):
        st = core.load()
        self.assertLessEqual(sum(bool(a.get("main")) for a in st["accounts"].values()), 1)
        for n in st["accounts"]:   # each login is under its own name
            who = core.identity(core.profile_dir(st, n))
            self.assertIn(who["email"], ("", f"{n}@example.com"))
        self.assertFalse(os.path.exists(core._swap_file()))

    @contextlib.contextmanager
    def cutting(self, nth):
        """Raises Cut before the nth change on disk made inside."""
        left = [nth]

        def cut(fn):
            def step(*a, **kw):
                if str(a[0]).startswith(self.root) and not str(a[0]).endswith(".lock"):
                    if left[0] == 0:
                        raise Cut()
                    left[0] -= 1
                return fn(*a, **kw)
            return step
        with mock.patch.object(os, "replace", cut(os.replace)), mock.patch.object(os, "remove", cut(os.remove)), \
                mock.patch.object(os, "open", cut(os.open)), mock.patch.object(shutil, "rmtree", cut(shutil.rmtree)):
            yield

    def cut_everywhere(self, act, check, meanwhile=lambda: None, sane=True):
        """Runs `act` again and again, cut off before its 1st, 2nd, … change on disk, each time from the same start."""
        keep = tempfile.mkdtemp()
        shutil.copytree(self.root, os.path.join(keep, "r"))
        for nth in range(200):
            shutil.rmtree(self.root)
            shutil.copytree(os.path.join(keep, "r"), self.root)
            try:
                with self.cutting(nth):
                    act()
            except Cut:
                pass
            else:
                self.assertGreater(nth, 3)
                return
            meanwhile()
            with self.subTest(cut_before_change=nth):
                if sane:
                    self.sane()
                check()
        self.fail("never came to an end")

    def test_a_switch_cut_off_anywhere(self):
        self.cut_everywhere(lambda: core.activate(core.load(), "b"),
                            lambda: self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b"}))

    def test_a_switch_cut_off_and_claude_renews_before_the_next_vesha(self):
        def check():
            self.assertEqual({n: rt.rstrip("+") for n, rt in self.where().items()}, {"a": "rt-a", "b": "rt-b"})
            self.assertEqual(sum(rt.count("+") for rt in self.where().values()), 1)   # the renewed one, not the used-up one

        def after_cut():
            self.renew(self.main)
        self.cut_everywhere(lambda: core.activate(core.load(), "b"), check, after_cut)

    def test_a_repair_cut_off_too(self):
        def twice():
            for nth in range(40):   # the next vesha is cut off as well, a little further each time
                with contextlib.suppress(Cut), self.cutting(nth):
                    core.load()
                self.renew(self.main)
        self.cut_everywhere(lambda: core.activate(core.load(), "b"),
                            lambda: self.assertEqual({n: rt.rstrip("+") for n, rt in self.where().items()},
                                                     {"a": "rt-a", "b": "rt-b"}), twice)

    def test_an_older_vesha_switched_since(self):
        def older():   # it knows no note: c moves in, whatever was in ~/.claude goes to the account it thinks is active
            if os.path.exists(core._swap_file()) and core._refresh_token(os.path.join(self.main, ".credentials.json")) == "rt-a":
                with open(core.STATE) as f:
                    st = json.load(f)
                if st["accounts"]["a"]["main"] and not os.path.exists(os.path.join(self.prof, "a")):
                    os.makedirs(os.path.join(self.prof, "a"))
                    shutil.copy(os.path.join(self.main, ".credentials.json"), os.path.join(self.prof, "a"))
                    shutil.copy(self.main_json, os.path.join(self.prof, "a"))
                    self.login(self.main, "c")
                    st["accounts"]["a"]["main"] = False
                    st["accounts"]["c"] = {"main": True, "email": "c@example.com", "org": "C"}
                    core.write_private(core.STATE, st)
                    self.older += 1
        self.older = 0

        def check():
            got = self.where()
            self.assertEqual(got, {"a": "rt-a", "b": "rt-b", **({"c": "rt-c"} if "c" in got else {})})
            self.assertEqual(sum(bool(a["main"]) for a in core.load()["accounts"].values()), 1)
        self.cut_everywhere(lambda: core.activate(core.load(), "b"), check, older, sane=False)
        self.assertGreater(self.older, 0)

    def test_a_note_that_makes_no_sense_is_set_aside(self):
        for bad in ("[]", "{}", "{", json.dumps({"name": "b", "main": "../../x", "old": None,
                                                 "new": {"claudeAiOauth": {"refreshToken": "x"}}, "old_id": None, "new_id": None})):
            with open(core._swap_file(), "w") as f:
                f.write(bad)
            self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b"})
            self.assertFalse(os.path.exists(core._swap_file()))

    def test_a_full_disk_does_not_keep_claude_from_starting(self):
        with contextlib.suppress(Cut), self.cutting(6):
            core.activate(core.load(), "b")
        self.assertTrue(os.path.exists(core._swap_file()))
        with mock.patch.object(core, "_finish_swap", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(core.resolve(core.load())[0], "a")

    def test_vesha_renews_while_a_switch_moves_the_login(self):
        import io
        for who in "ab":
            with self.subTest(renewing=who):
                self.tearDown()
                self.setUp()
                d = self.main if who == "a" else os.path.join(self.prof, "b")

                def answer(*_a, who=who, **_kw):
                    core.activate(core.load(), "b")
                    return io.BytesIO(json.dumps({"access_token": "at", "refresh_token": f"rt-{who}+", "expires_in": 60}).encode())
                with mock.patch("urllib.request.urlopen", answer):
                    core._refresh(d, core.read_credentials(d))
                self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b", who: f"rt-{who}+"})

    def end(self, d):
        """A login that has ended: Claude keeps the file, and what else is in it, and empties the tokens."""
        c = core.read_credentials(d)
        c["claudeAiOauth"].update(refreshToken="", accessToken="", refreshTokenExpiresAt=0)
        core.write_private(os.path.join(d, ".credentials.json"), c)

    def test_claude_gives_up_on_the_old_login_right_after_the_switch(self):
        with mock.patch.object(core.time, "sleep", lambda s: self.end(self.main)):   # it writes the emptied file over the new one
            core.activate(core.load(), "b")
        self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b"})

    def test_two_accounts_signed_in_at_the_same_time(self):
        for apart in (0, 400, 4000, 9000):
            with self.subTest(apart=apart):
                self.tearDown()
                self.setUp()
                for d, end in ((self.main, 4102444800000), (os.path.join(self.prof, "b"), 4102444800000 + apart)):
                    c = core.read_credentials(d)
                    c["claudeAiOauth"]["refreshTokenExpiresAt"] = end
                    core.write_private(os.path.join(d, ".credentials.json"), c)
                self.cut_everywhere(lambda: core.activate(core.load(), "b"),
                                    lambda: self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b"}))
                self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b"})

    def test_two_logins_that_end_together_and_one_is_renewed(self):
        """Which one was renewed is told by the nearer end. Within a second it can't be told: then nothing is lost."""
        for apart in (0, 400, 3000, 9000):
            for renews in (self.main, os.path.join(self.prof, "b")):
                self.tearDown()
                self.setUp()
                renews = self.main if renews.endswith(".claude") else os.path.join(self.prof, "b")
                for d, end in ((self.main, 4102444800000), (os.path.join(self.prof, "b"), 4102444800000 + apart)):
                    c = core.read_credentials(d)
                    c["claudeAiOauth"]["refreshTokenExpiresAt"] = end
                    core.write_private(os.path.join(d, ".credentials.json"), c)

                def check(apart=apart):
                    got = {n: (rt or "").rstrip("+") for n, rt in self.where().items()}
                    if apart >= 1000:
                        self.assertEqual(got, {"a": "rt-a", "b": "rt-b"})
                    places = [self.main] + [os.path.join(self.prof, n) for n in os.listdir(self.prof)]
                    disk = {(core._refresh_token(os.path.join(d, ".credentials.json")) or "").rstrip("+") for d in places}
                    self.assertLessEqual({"rt-a", "rt-b"}, disk)
                self.cut_everywhere(lambda: core.activate(core.load(), "b"), check, lambda renews=renews: self.renew(renews), sane=False)

    def test_automatic_switching_passes_over_a_login_that_has_ended(self):
        self.login(os.path.join(self.prof, "c"), "c")
        st = core.load()
        st["accounts"]["c"] = {"main": False, "email": "c@example.com", "org": "C"}
        self.end(os.path.join(self.prof, "b"))
        room = {n: {"five_hour": {"pct": p, "resets_at": None}} for n, p in (("a", 99), ("b", 1), ("c", 50))}
        self.assertEqual(core.auto_next(st, room), ("c", None))
        self.assertEqual(core.next_account(st), "c")
        self.login(os.path.join(self.prof, "b"), "b")   # its tokens are still there, but its day is past
        c = core.read_credentials(os.path.join(self.prof, "b"))
        c["claudeAiOauth"]["refreshTokenExpiresAt"] = 1000
        core.write_private(os.path.join(self.prof, "b", ".credentials.json"), c)
        self.assertEqual(core.auto_next(st, room), ("c", None))

    def test_the_active_login_has_ended(self):
        for act, left in ((lambda: core.activate(core.load(), "b"), {"a": None, "b": "rt-b"}),
                          (lambda: core.remove(core.load(), "a"), {"b": "rt-b"})):
            self.tearDown()
            self.setUp()
            self.end(self.main)
            act()
            self.assertEqual({n: t or None for n, t in self.where().items()}, left)
            self.assertTrue(core.load()["accounts"]["b"]["main"])
            self.assertFalse(os.path.exists(os.path.join(self.prof, "b")))   # in one place only
            self.sane()

    def test_a_switch_from_an_ended_login_cut_off_anywhere(self):
        self.end(self.main)
        self.cut_everywhere(lambda: core.activate(core.load(), "b"), lambda: self.assertEqual(self.where()["b"], "rt-b"))

    def test_the_next_login_has_ended_or_is_none(self):
        b = os.path.join(self.prof, "b")
        for spoil in (lambda: self.end(b), lambda: core.write_private(os.path.join(b, ".credentials.json"), {"mcpOAuth": {"x": 1}})):
            spoil()
            with self.assertRaisesRegex(core.VeshaError, "vesha login b"):
                core.activate(core.load(), "b")
            self.assertEqual(self.where()["a"], "rt-a")
            self.assertEqual([x for x in os.listdir(self.state) if "swap" in x], [])
        core.remove(core.load(), "a")   # b can't take over: ~/.claude is signed out
        self.assertIsNone(core.load()["default"])
        self.assertEqual(list(core.load()["accounts"]), ["b"])

    def test_cut_off_and_then_someone_vesha_does_not_know_signs_in(self):
        cred = ".credentials.json"
        want = []

        def stranger():   # claude's /login replaces what is in ~/.claude, as it always does
            with open(core.STATE) as f:
                b_active = json.load(f)["default"] == "b"
            want[:] = ["rt-a"] * os.path.exists(core._swap_file()) + ["rt-b"] * (not b_active)
            self.login(self.main, "stranger")

        def check():
            core.load()   # the next vesha
            kept = [core._refresh_token(os.path.join(self.prof, n, cred)) for n in "ab"]
            for login in want:
                self.assertIn(login, kept)
            self.assertEqual(core._refresh_token(os.path.join(self.main, cred)), "rt-stranger")
        self.cut_everywhere(lambda: core.activate(core.load(), "b"), check, stranger, sane=False)

    def test_reading_waits_for_the_note_not_for_the_lock(self):
        held, go = threading.Event(), threading.Event()

        def switch():
            with core.changing():
                open(core._swap_file(), "w").close()
                held.set()
                go.wait(5)
                os.remove(core._swap_file())
                held.clear()
                go.clear()
                go.wait(5)   # the note is gone, the lock is kept: as while activate looks once more
        t = threading.Thread(target=switch)
        t.start()
        held.wait(5)
        reader = threading.Thread(target=core.load)
        reader.start()
        reader.join(0.1)
        self.assertTrue(reader.is_alive())
        go.set()
        reader.join(2)
        self.assertFalse(reader.is_alive())
        self.assertTrue(t.is_alive())
        go.set()
        t.join(5)

    def test_the_cursor_stays_on_its_account_when_another_goes(self):
        from vesha import tui
        for who in "cd":
            self.login(os.path.join(self.prof, who), who)
        st = core.load()
        st["accounts"].update({n: {"main": False, "email": f"{n}@example.com", "org": n.upper()} for n in "cd"})
        core.save(st)
        app = tui.App.__new__(tui.App)
        app.__dict__.update(st=core.load(), looked=0, state_at=0, mode="NORMAL", signin=None,
                            sel={"accounts": 0, "folders": 0})
        app.look()
        for on, goes, then in (("c", "b", "c"), ("d", "d", "c")):
            app.sel["accounts"] = app.names().index(on)
            core.remove(core.load(), goes)
            app.looked = 0
            app.look()
            self.assertEqual(app.names()[app.sel["accounts"]], then)

    def test_it_says_what_helps_when_two_logins_sit_in_the_wrong_place(self):
        shutil.rmtree(os.path.join(self.prof, "b"))
        self.login(os.path.join(self.prof, "b"), "c")
        st = core.load()
        st["accounts"]["c"] = {"main": False, "email": "c@example.com", "org": "C"}
        core.save(st)
        with self.assertRaisesRegex(core.VeshaError, "vesha login c"):
            core.remove(core.load(), "b")

    def test_two_threads_take_turns(self):
        other = threading.Thread(target=lambda: core.activate(core.load(), "b"))
        with core.changing():
            other.start()
            other.join(0.3)
            self.assertTrue(other.is_alive())
            self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b"})
            self.assertEqual(core.load()["default"], "a")
        other.join(5)
        self.assertEqual(core.load()["default"], "b")
        self.sane()

    def test_a_renamed_organisation_can_be_renewed(self):
        for d, name in ((self.main_json, "A"), (self.main_json, "New")):   # before and after Claude learned of it
            core.write_private(d, {"oauthAccount": {"emailAddress": "a@example.com", "organizationName": name, "organizationUuid": "u"}})
            s = self.staged("a")
            core.write_private(os.path.join(s, ".claude.json"),
                               {"oauthAccount": {"emailAddress": "a@example.com", "organizationName": "New", "organizationUuid": "u"}})
            core.install_login(core.load(), "a", s)
            self.assertEqual(core.load()["accounts"]["a"]["org"], "New")
            st = core.load()
            st["accounts"]["a"]["org"] = "A"
            core.save(st)

    def test_a_renewal_cut_off_anywhere(self):
        self.cut_everywhere(lambda: core.install_login(core.load(), "a", self.staged("a")),
                            lambda: (self.assertEqual(self.where()["b"], "rt-b"), self.assertIn(self.where()["a"], ("rt-a", "new-a"))))

    def test_a_removal_cut_off_anywhere_and_tried_again(self):
        def again():
            self.assertEqual(self.where()["b"], "rt-b")
            if "a" in core.load()["accounts"]:
                core.remove(core.load(), "a")
            self.assertEqual(self.where(), {"b": "rt-b"})
            self.sane()
        self.cut_everywhere(lambda: core.remove(core.load(), "a"), again)

    def test_a_switch_while_the_browser_is_open(self):
        for who, main in (("a", "b"), ("b", "b")):
            old, staged = core.load(), self.staged(who)
            core.activate(core.load(), main)
            core.install_login(old, who, staged)
            self.sane()
            self.assertEqual(self.where(), {"a": "new-a", "b": "rt-b" if who == "a" else "new-b"})

    def test_a_switch_while_remove_asks(self):
        for name, was in (("a", True), ("b", False)):
            old = core.load()
            core.activate(core.load(), "b" if name == "a" else "b")
            if name == "b":
                old["accounts"]["b"]["main"] = False
            with self.assertRaises(core.VeshaError):
                core.remove(old, name, was_main=was)
            self.assertEqual(self.where(), {"a": "rt-a", "b": "rt-b"})

    def test_a_signed_out_active_account_can_be_removed(self):
        os.remove(os.path.join(self.main, ".credentials.json"))
        core.remove(core.load(), "a")
        self.assertEqual(self.where(), {"b": "rt-b"})
        self.assertTrue(core.load()["accounts"]["b"]["main"])

    def test_renewing_keeps_the_other_logins_in_the_file(self):
        core.install_login(core.load(), "a", self.staged("a"))
        self.assertEqual(core.read_credentials(self.main)["mcpOAuth"], {"server": "kept"})
        self.assertEqual(self.where()["a"], "new-a")

    def test_a_login_vesha_does_not_know_is_never_deleted_or_overwritten(self):
        self.login(self.main, "stranger")
        for act in (lambda: core.remove(core.load(), "a"), lambda: core.install_login(core.load(), "a", self.staged("a"))):
            with self.assertRaisesRegex(core.VeshaError, "stranger@example.com"):
                act()
        self.assertEqual(core._refresh_token(os.path.join(self.main, ".credentials.json")), "rt-stranger")

    def test_an_account_without_a_recorded_organisation_can_be_renewed(self):
        st = core.load()
        st["accounts"]["b"]["org"] = ""
        core.save(st)
        core.install_login(core.load(), "b", self.staged("b"))
        self.assertEqual((self.where()["b"], core.load()["accounts"]["b"]["org"]), ("new-b", "B"))

    def test_a_login_without_an_account_is_not_taken_for_one(self):
        d = self.staged("b")
        os.remove(os.path.join(d, ".claude.json"))
        with self.assertRaises(core.VeshaError):
            core.install_login(core.load(), "b", d)
        self.assertEqual(self.where()["b"], "rt-b")

    def test_what_a_killed_sign_in_left_goes_with_the_next(self):
        gone = os.path.join(self.state, "signin", "a-999999999-1")
        self.login(gone, "a")
        d = core.staging_dir("b")
        self.assertFalse(os.path.exists(gone))
        self.assertTrue(os.path.isdir(d))

    def test_one_vesha_at_a_time(self):
        code = ("import fcntl,sys,time; f=open(sys.argv[1],'a'); fcntl.flock(f,fcntl.LOCK_EX); print('locked',flush=True); "
                "sys.stdin.read()")
        p = subprocess.Popen([sys.executable, "-c", code, os.path.join(self.state, "accounts.lock")],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        p.stdout.readline()
        t = threading.Thread(target=lambda: core.activate(core.load(), "b"))
        t.start()
        t.join(0.3)
        self.assertTrue(t.is_alive())
        self.assertEqual(self.where()["a"], "rt-a")
        p.communicate()
        t.join(5)
        self.assertTrue(core.load()["accounts"]["b"]["main"])

if __name__ == "__main__":
    unittest.main()
