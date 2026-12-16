# hevy-routines

CLI mirroring a Hevy workout split into local JSON. Standard library only.

**Hevy (the app) is the source of truth.** Run `python3 hevy.py pull`
before making any other change or claim about the current split — never
assume `routines.json` is up to date.

Only update routines managed by this repo: those listed in
`routines.json` (with a `hevy_id`) that live in the Hevy folder named by
its `folder_title`. Never update any other routine or folder, and never
add DELETE. `request()` in `hevy.py` asserts
`method in {"GET", "POST", "PUT"}` — keep that assertion.
`update-routines` checks each target's folder on Hevy before any PUT —
keep that check. `create-routines` only ever creates new routines (skips
existing titles).

## Editing flow

1. `python3 hevy.py pull` — mirrors Hevy into `routines.json`,
   `mapping.json`, `hevy/*.json`.
2. Edit either in the Hevy app (then `pull` again) or by hand in
   `routines.json`.
3. `python3 hevy.py create-routines --folder-id <id> --apply` — only for
   routine titles that don't exist in Hevy yet.
   `python3 hevy.py update-routines --title <title> --apply` — overwrite
   an existing managed routine with its `routines.json` entry, then `pull`.
4. `python3 hevy.py readme` — run this after every `pull` to keep
   README.md's split showcase in sync. Usage docs live in
   `docs/GUIDE.md`; README.md is the public showcase and must not link to it.

## Secrets

`.env` holds `HEVY_API_KEY`. Never print, log, or commit it.

Do not run `git init` unless explicitly asked.
