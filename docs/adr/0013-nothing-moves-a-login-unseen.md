# 13. Nothing moves a login unseen

**Status:** Accepted (refines 9)  
**Date:** 2026-12-27

## Context

An account's login exists once (ADR 9: moved, never copied), so a mistake with it can't be undone, only signed in again.
Three things act on logins at the same time: the watcher, the switcher and the commands. A review of v0.8.0 before its
release found that signing in again and removing decided what to do *before* a browser sign-in or a question, and did it
after: a switch in between and another account's only login was overwritten or deleted. Cutting a switch off half-way
(a crash, a full disk) could lose a login too; that was so in every version.

## Decision

- Everything that moves a login or changes the accounts runs under one lock (`accounts.lock`, `core.changing`), and
  reads the accounts again inside it.
- A login is overwritten or deleted only when it belongs to the account it's done for (`core.check_owner`). If it's
  someone else's, and the only one there is, vesha stops and names it.
- A switch is written down first, whole, with both logins (`swap.json`, readable only by you). Whatever cuts it off, the
  next vesha finishes it from there and deletes the note.
- The files are the truth, the note only helps: Claude renews logins meanwhile. A login is taken from the note only when
  no file holds it any more. It's recognised by the day it ends (give or take seconds), which a renewal leaves
  alone, not only by its token. Without such a date, its token alone
  counts. When both logins of a switch end within seconds of each other, the nearer end decides; within one second nothing
  can, and vesha doesn't guess: both are kept.
- When something else has switched since (an older vesha, a `/login`), the note is not carried out; vesha only sees that
  neither login is gone.
- vesha renews a token without the lock (the answer can take 15 s) and writes it, under the lock, to where the login is by
  then.

## Consequences

- A command may wait a second for another one to finish.
- For as long as a switch takes, both logins are also in `swap.json`.
- A full disk can keep a switch unfinished. Reading, and starting `claude`, go on; switching waits for room.
- An account whose login has ended can be left or removed; it can't be switched to before `vesha login`.
- What isn't covered: two logins that end within a second or two of each other, when Claude renews the incoming one in the
  0.8 s right after a switch (it's taken for the old one, as in every version before).
- What isn't covered: an older vesha (before 0.8.0) switching at the same second as this one: it knows no lock.
- The tests cut switching, renewing and removing off before each change on disk (`NothingLost`).
