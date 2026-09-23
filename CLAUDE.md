# hevy-routines

CLI mirroring a Hevy workout split into local JSON. Standard library only.

**Hevy (the app) is the source of truth.** Run `python3 hevy.py pull`
before making any other change or claim about the current split — never
assume `routines.json` is up to date.

Never add PUT/DELETE or any other destructive call. `request()` in
`hevy.py` asserts `method in {"GET", "POST"}` — keep that assertion.
`create-routines` only ever creates new routines (skips existing titles);
it must never update or delete one.

## Editing flow

1. `python3 hevy.py pull` — mirrors Hevy into `routines.json`,
   `mapping.json`, `hevy/*.json`.
2. Edit either in the Hevy app (then `pull` again) or by hand in
   `routines.json`.
3. `python3 hevy.py create-routines --folder-id <id> --apply` — only for
   routine titles that don't exist in Hevy yet.
4. `python3 hevy.py readme` — run this after every `pull` to keep
   README.md's split tables in sync.

## Secrets

`.env` holds `HEVY_API_KEY`. Never print, log, or commit it.

Do not run `git init` unless explicitly asked.
