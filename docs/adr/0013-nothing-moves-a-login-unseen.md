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

## Consequences

- A command may wait a second for another one to finish.
- For as long as a switch takes, both logins are also in `swap.json`.
- What isn't covered: Claude renewing a login itself in the moment between a cut-off switch and the next vesha.
- The tests cut switching, renewing and removing off before each change on disk (`NothingLost`).
