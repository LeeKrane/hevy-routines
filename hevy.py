#!/usr/bin/env python3
"""CLI for building Hevy routines from routines.json.

Standard library only. Issues GET, POST and PUT requests to the Hevy API --
never DELETE. PUT is only used by `update-routines`, and only on routines
that live in the folder named by routines.json's folder_title.
"""

import argparse
import difflib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ENV_PATH = SCRIPT_DIR / ".env"
CACHE_DIR = SCRIPT_DIR / "cache"
TEMPLATES_CACHE = CACHE_DIR / "exercise_templates.json"
ROUTINES_SPEC_PATH = SCRIPT_DIR / "routines.json"
MAPPING_PATH = SCRIPT_DIR / "mapping.json"
HEVY_DIR = SCRIPT_DIR / "hevy"
README_PATH = SCRIPT_DIR / "README.md"
SPLIT_START = "<!-- split:start -->"
SPLIT_END = "<!-- split:end -->"

BASE_URL = "https://api.hevyapp.com"


# ---------------------------------------------------------------------------
# env / api key
# ---------------------------------------------------------------------------

def parse_env_file(path):
    """Minimal KEY=VALUE parser. Ignores blank lines and lines starting
    with '#'. Does not support quoting or escaping."""
    values = {}
    if not path.is_file():
        return values
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def get_api_key():
    env_values = parse_env_file(ENV_PATH)
    key = env_values.get("HEVY_API_KEY") or os.environ.get("HEVY_API_KEY")
    if not key:
        sys.exit(
            "HEVY_API_KEY is not set. Put it in .env next to hevy.py "
            "(HEVY_API_KEY=...) or export it as an environment variable. "
            "Get a key at https://hevy.com/settings?developer (requires "
            "Hevy Pro)."
        )
    return key


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def request(method, path, api_key, params=None, json_body=None, timeout=30):
    """Single request helper. Only GET, POST and PUT are ever allowed."""
    assert method in {"GET", "POST", "PUT"}, f"refusing to issue {method} request"

    url = f"{BASE_URL}{path}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"

    data = None
    headers = {
        "api-key": api_key,
        "Accept": "application/json",
    }
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code} {exc.reason} for {method} {path}", file=sys.stderr)
        print(body, file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"Request failed for {method} {path}: {exc.reason}", file=sys.stderr)
        sys.exit(1)

    if not body:
        return {}
    return json.loads(body)


def safe_get(path, api_key, timeout=30):
    """Like request('GET', ...) but returns None instead of exiting on
    failure. Used where a fallback is available."""
    url = f"{BASE_URL}{path}"
    headers = {"api-key": api_key, "Accept": "application/json"}
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except (urllib.error.HTTPError, urllib.error.URLError) as exc:
        print(f"warning: GET {path} failed: {exc}", file=sys.stderr)
        return None
    if not body:
        return {}
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# paging helpers
# ---------------------------------------------------------------------------

def fetch_all_pages(api_key, path, list_key, page_size):
    """Pages through a Hevy list endpoint until page > page_count."""
    items = []
    page = 1
    page_count = 1
    while page <= page_count:
        data = request(
            "GET", path, api_key, params={"page": page, "pageSize": page_size}
        )
        page_count = data.get("page_count", page)
        items.extend(data.get(list_key, []))
        page += 1
    return items


# ---------------------------------------------------------------------------
# subcommand: templates
# ---------------------------------------------------------------------------

def cmd_templates(args):
    api_key = get_api_key()
    templates = fetch_all_pages(
        api_key, "/v1/exercise_templates", "exercise_templates", page_size=100
    )
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    TEMPLATES_CACHE.write_text(json.dumps(templates, indent=2))

    custom_count = sum(1 for t in templates if t.get("is_custom"))
    print(f"Fetched {len(templates)} exercise templates ({custom_count} custom).")
    print(f"Saved to {TEMPLATES_CACHE}")


# ---------------------------------------------------------------------------
# subcommand: folders
# ---------------------------------------------------------------------------

def cmd_folders(args):
    api_key = get_api_key()
    folders = fetch_all_pages(
        api_key, "/v1/routine_folders", "routine_folders", page_size=10
    )
    for folder in folders:
        print(f"{folder.get('id')}\t{folder.get('title')}")
    print(f"({len(folders)} folders)", file=sys.stderr)


# ---------------------------------------------------------------------------
# subcommand: routines
# ---------------------------------------------------------------------------

def cmd_routines(args):
    api_key = get_api_key()
    routines = fetch_all_pages(api_key, "/v1/routines", "routines", page_size=10)
    for routine in routines:
        print(f"{routine.get('id')}\t{routine.get('title')}\t{routine.get('folder_id')}")
    print(f"({len(routines)} routines)", file=sys.stderr)


# ---------------------------------------------------------------------------
# subcommand: pull (Hevy -> local mirror)
# ---------------------------------------------------------------------------

def exercise_kind(ex, templates_by_id):
    """Classify a raw Hevy routine-exercise's kind: 'duration', 'reps', or
    'weight_reps'."""
    sets = ex.get("sets", [])
    if any(s.get("duration_seconds") is not None for s in sets):
        return "duration"

    template = templates_by_id.get(ex.get("exercise_template_id"))
    if template and template.get("type") in ("reps_only", "bodyweight_reps"):
        return "reps"

    if not template:
        all_weight_null = all(s.get("weight_kg") is None for s in sets)
        has_rep_range = any(s.get("rep_range") for s in sets)
        if all_weight_null and has_rep_range:
            return "reps"

    return "weight_reps"


def first_rep_range(ex):
    for s in ex.get("sets", []):
        rr = s.get("rep_range")
        if rr:
            return [rr.get("start"), rr.get("end")]
    return None


def first_duration(ex):
    for s in ex.get("sets", []):
        if s.get("duration_seconds") is not None:
            return s.get("duration_seconds")
    return None


def build_routine_entry(raw_routine, templates_by_id, old_search_by_name, old_notes_by_title):
    title = raw_routine.get("title", "")
    exercises_out = []
    for ex in raw_routine.get("exercises", []):
        template = templates_by_id.get(ex.get("exercise_template_id"))
        if template:
            name = template.get("title")
        else:
            name = ex.get("title") or ex.get("exercise_template_id")

        kind = exercise_kind(ex, templates_by_id)
        raw_sets = ex.get("sets", [])
        work = {"sets": [s for s in raw_sets if s.get("type") != "warmup"] or raw_sets}

        entry = {"exercise": name}
        search = old_search_by_name.get(name)
        if search:
            entry["search"] = search
        entry["template_id"] = ex.get("exercise_template_id")
        entry["kind"] = kind
        entry["sets"] = len(work["sets"])
        set_type = work["sets"][0].get("type") if work["sets"] else None
        if set_type and set_type != "normal":
            entry["set_type"] = set_type
        if kind == "duration":
            entry["duration_seconds"] = first_duration(work)
        else:
            entry["rep_range"] = first_rep_range(work)
        entry["rest_seconds"] = ex.get("rest_seconds")
        notes = ex.get("notes")
        if notes:
            entry["notes"] = notes
        entry["set_list"] = [
            {k: v for k, v in s.items() if v is not None and k != "index"} for s in raw_sets
        ]
        exercises_out.append(entry)

    return {
        "title": title,
        "hevy_id": raw_routine.get("id"),
        "notes": old_notes_by_title.get(title, ""),
        "exercises": exercises_out,
    }


def cmd_pull(args):
    api_key = get_api_key()

    if not TEMPLATES_CACHE.is_file():
        print(f"{TEMPLATES_CACHE} not found, fetching templates first.", file=sys.stderr)
        cmd_templates(args)

    templates = load_templates_cache()
    templates_by_id = {t.get("id"): t for t in templates}

    old_spec = load_routines_spec() if ROUTINES_SPEC_PATH.is_file() else {}
    folder_title = old_spec.get("folder_title")
    if not folder_title:
        sys.exit(f"{ROUTINES_SPEC_PATH} has no folder_title to pull.")

    old_search_by_name = {}
    old_notes_by_title = {}
    for routine in old_spec.get("routines", []):
        old_notes_by_title[routine.get("title")] = routine.get("notes", "")
        for ex in routine.get("exercises", []):
            name = ex.get("exercise")
            if name and name not in old_search_by_name and ex.get("search"):
                old_search_by_name[name] = ex["search"]

    folders = fetch_all_pages(
        api_key, "/v1/routine_folders", "routine_folders", page_size=10
    )
    folder = next((f for f in folders if f.get("title") == folder_title), None)
    if folder is None:
        sys.exit(f"No routine folder titled {folder_title!r} found on Hevy.")
    folder_id = folder.get("id")

    all_routines = fetch_all_pages(api_key, "/v1/routines", "routines", page_size=10)
    matching = [r for r in all_routines if r.get("folder_id") == folder_id]

    raw_routines = []
    for item in matching:
        detail = safe_get(f"/v1/routines/{item.get('id')}", api_key)
        if detail and isinstance(detail.get("routine"), dict):
            raw_routines.append(detail["routine"])
        else:
            print(
                f"warning: detail fetch failed for {item.get('title')!r}, "
                "using list data",
                file=sys.stderr,
            )
            raw_routines.append(item)

    raw_routines.sort(key=lambda r: r.get("title", ""))

    HEVY_DIR.mkdir(parents=True, exist_ok=True)
    for raw in raw_routines:
        title = raw.get("title", "untitled")
        (HEVY_DIR / f"{title}.json").write_text(json.dumps(raw, indent=2))
    (HEVY_DIR / "_all.json").write_text(json.dumps(raw_routines, indent=2))

    new_routines = [
        build_routine_entry(raw, templates_by_id, old_search_by_name, old_notes_by_title)
        for raw in raw_routines
    ]
    new_routines.sort(key=lambda r: r["title"])

    new_spec = {"folder_title": folder_title, "routines": new_routines}
    ROUTINES_SPEC_PATH.write_text(json.dumps(new_spec, indent=2))

    old_mapping = load_mapping()
    new_mapping = dict(old_mapping)
    for routine in new_routines:
        for ex in routine["exercises"]:
            tid = ex.get("template_id")
            if tid:
                new_mapping[ex["exercise"]] = tid
    MAPPING_PATH.write_text(json.dumps(new_mapping, indent=1))

    print(
        f"Pulled {len(new_routines)} routines from folder {folder_title!r} "
        f"(id={folder_id})."
    )
    for routine in new_routines:
        print(f"\n{routine['title']} (hevy_id={routine['hevy_id']}):")
        for ex in routine["exercises"]:
            print(f"  - {ex['exercise']}: {ex['sets']} sets")
    print(f"\nSaved raw routines to {HEVY_DIR}/")
    print(f"Regenerated {ROUTINES_SPEC_PATH} and {MAPPING_PATH}")


# ---------------------------------------------------------------------------
# matching
# ---------------------------------------------------------------------------

def load_templates_cache():
    if not TEMPLATES_CACHE.is_file():
        sys.exit(
            f"{TEMPLATES_CACHE} not found. Run `hevy.py templates` first."
        )
    return json.loads(TEMPLATES_CACHE.read_text())


def load_routines_spec():
    if not ROUTINES_SPEC_PATH.is_file():
        sys.exit(f"{ROUTINES_SPEC_PATH} not found.")
    return json.loads(ROUTINES_SPEC_PATH.read_text())


def load_mapping():
    if not MAPPING_PATH.is_file():
        return {}
    return json.loads(MAPPING_PATH.read_text())


def distinct_exercises(spec):
    """Returns an ordered dict of exercise name -> search terms, using the
    first occurrence of each distinct exercise name."""
    seen = {}
    for routine in spec.get("routines", []):
        for exercise in routine.get("exercises", []):
            name = exercise["exercise"]
            if name not in seen:
                seen[name] = exercise.get("search", [])
    return seen


def find_matches(name, search_terms, templates):
    """Returns (kind, [matching templates]) where kind is one of
    'exact', 'search', 'fuzzy', 'none'."""
    name_lower = name.lower()

    exact = [t for t in templates if t.get("title", "").strip().lower() == name_lower]
    if exact:
        return "exact", exact

    if search_terms:
        search_hits = [
            t
            for t in templates
            if all(term.lower() in t.get("title", "").lower() for term in search_terms)
        ]
        if search_hits:
            return "search", search_hits

    titles = [t.get("title", "") for t in templates]
    close = difflib.get_close_matches(name, titles, n=4, cutoff=0.6)
    if close:
        by_title = {}
        for t in templates:
            by_title.setdefault(t.get("title", ""), t)
        fuzzy_hits = [by_title[title] for title in close if title in by_title]
        if fuzzy_hits:
            return "fuzzy", fuzzy_hits

    return "none", []


def cmd_match(args):
    templates = load_templates_cache()
    spec = load_routines_spec()
    mapping = load_mapping()
    exercises = distinct_exercises(spec)

    templates_by_id = {t.get("id"): t for t in templates}

    rows = []
    for name, search_terms in exercises.items():
        if name in mapping:
            template = templates_by_id.get(mapping[name])
            if template is None:
                rows.append(
                    (name, "mapped", f"<unknown id {mapping[name]}>", mapping[name], "?", "?", [])
                )
            else:
                rows.append(
                    (
                        name,
                        "mapped",
                        template.get("title", ""),
                        template.get("id", ""),
                        template.get("is_custom", ""),
                        template.get("equipment_category", ""),
                        [],
                    )
                )
            continue

        kind, matches = find_matches(name, search_terms, templates)
        if not matches:
            rows.append((name, "?", "<no match>", "", "", "", []))
            continue

        best = matches[0]
        alternatives = [t.get("title", "") for t in matches[1:4]]
        label = "exact" if kind == "exact" else "?"
        rows.append(
            (
                name,
                label,
                best.get("title", ""),
                best.get("id", ""),
                best.get("is_custom", ""),
                best.get("equipment_category", ""),
                alternatives,
            )
        )

    headers = ["plan name", "match", "best match title", "template id", "is_custom", "equipment", "alternatives"]
    str_rows = [
        [
            r[0],
            r[1],
            r[2],
            str(r[3]),
            str(r[4]),
            str(r[5]),
            ", ".join(r[6]) if r[6] else "",
        ]
        for r in rows
    ]

    widths = [
        max(len(headers[i]), *(len(row[i]) for row in str_rows)) if str_rows else len(headers[i])
        for i in range(len(headers))
    ]

    def fmt_row(cells):
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(cells))

    print(fmt_row(headers))
    print("  ".join("-" * w for w in widths))
    for row in str_rows:
        print(fmt_row(row))


# ---------------------------------------------------------------------------
# subcommand: create-folder
# ---------------------------------------------------------------------------

def cmd_create_folder(args):
    api_key = get_api_key()
    folders = fetch_all_pages(
        api_key, "/v1/routine_folders", "routine_folders", page_size=10
    )
    for folder in folders:
        if folder.get("title") == args.title:
            print(
                f"A folder titled {args.title!r} already exists (id={folder.get('id')}).",
                file=sys.stderr,
            )
            sys.exit(1)

    result = request(
        "POST",
        "/v1/routine_folders",
        api_key,
        json_body={"routine_folder": {"title": args.title}},
    )
    folder = result.get("routine_folder", result)
    if isinstance(folder, list):
        folder = folder[0] if folder else {}
    print(folder.get("id"))


# ---------------------------------------------------------------------------
# routine body construction
# ---------------------------------------------------------------------------

def build_set(exercise):
    kind = exercise["kind"]
    set_type = exercise.get("set_type", "normal")
    if kind == "weight_reps":
        start, end = exercise["rep_range"]
        return {
            "type": set_type,
            "weight_kg": None,
            "reps": None,
            "rep_range": {"start": start, "end": end},
        }
    if kind == "reps":
        start, end = exercise["rep_range"]
        return {
            "type": set_type,
            "reps": None,
            "rep_range": {"start": start, "end": end},
        }
    if kind == "duration":
        return {
            "type": set_type,
            "duration_seconds": exercise["duration_seconds"],
        }
    raise ValueError(f"unknown exercise kind: {kind!r}")


def build_routine_body(routine_entry, folder_id, mapping):
    exercises_body = []
    for exercise in routine_entry["exercises"]:
        template_id = exercise.get("template_id") or mapping.get(exercise["exercise"])
        if "set_list" in exercise:
            sets = [dict(s) for s in exercise["set_list"]]
            work = [s for s in sets if s.get("type") != "warmup"] or sets
            if len(work) != exercise["sets"]:
                sys.exit(
                    f"{routine_entry['title']}/{exercise['exercise']}: sets={exercise['sets']} "
                    f"but set_list has {len(work)} working sets. Edit set_list."
                )
        else:
            set_body = build_set(exercise)
            sets = [dict(set_body) for _ in range(exercise["sets"])]
        exercises_body.append(
            {
                "exercise_template_id": template_id,
                "superset_id": None,
                "rest_seconds": exercise.get("rest_seconds"),
                "notes": exercise.get("notes", ""),
                "sets": sets,
            }
        )

    return {
        "routine": {
            "title": routine_entry["title"],
            "folder_id": folder_id,
            "notes": routine_entry.get("notes", ""),
            "exercises": exercises_body,
        }
    }


def distinct_template_ids(spec):
    """Returns a dict of exercise name -> template_id, using the first
    routines.json exercise entry that carries a non-empty template_id."""
    ids = {}
    for routine in spec.get("routines", []):
        for exercise in routine.get("exercises", []):
            name = exercise["exercise"]
            tid = exercise.get("template_id")
            if tid and name not in ids:
                ids[name] = tid
    return ids


def cmd_create_routines(args):
    spec = load_routines_spec()
    mapping = load_mapping()
    spec_template_ids = distinct_template_ids(spec)

    exercises = distinct_exercises(spec)
    unmapped = [
        name
        for name in exercises
        if name not in spec_template_ids and name not in mapping
    ]
    if unmapped:
        print(
            "The following exercises have no template_id in routines.json "
            "and are not mapped in mapping.json:",
            file=sys.stderr,
        )
        for name in unmapped:
            print(f"  - {name}", file=sys.stderr)
        sys.exit(1)

    bodies = [
        build_routine_body(routine_entry, args.folder_id, mapping)
        for routine_entry in spec.get("routines", [])
    ]

    if not args.apply:
        for body in bodies:
            print(json.dumps(body, indent=2))
        return

    api_key = get_api_key()
    existing = fetch_all_pages(api_key, "/v1/routines", "routines", page_size=10)
    existing_titles = {r.get("title") for r in existing}

    for body in bodies:
        title = body["routine"]["title"]
        if title in existing_titles:
            print(f"Skipping {title!r}: routine with this title already exists.")
            continue
        result = request("POST", "/v1/routines", api_key, json_body=body)
        routine = result.get("routine", result)
        if isinstance(routine, list):
            routine = routine[0] if routine else {}
        print(f"Created {title!r}: id={routine.get('id')}")
        time.sleep(1)


# ---------------------------------------------------------------------------
# subcommand: update-routines
# ---------------------------------------------------------------------------

def keep_logged_values(body, live, routine_entry):
    """Copies weight_kg and reps already set on Hevy into the PUT body, so an
    update does not erase them. Exercises match by template id, in order;
    sets match by index."""
    pool = {}
    for ex in live.get("exercises", []):
        pool.setdefault(ex.get("exercise_template_id"), []).append(ex)
    for ex, spec_ex in zip(body["routine"]["exercises"], routine_entry["exercises"]):
        matches = pool.get(ex["exercise_template_id"])
        if not matches:
            continue
        live_sets = matches.pop(0).get("sets", [])
        if "set_list" in spec_ex:
            continue
        for new_set, old_set in zip(ex["sets"], live_sets):
            for key in ("weight_kg", "reps"):
                if old_set.get(key) is not None:
                    new_set[key] = old_set[key]


def cmd_update_routines(args):
    spec = load_routines_spec()
    mapping = load_mapping()
    folder_title = spec.get("folder_title")
    if not folder_title:
        sys.exit(f"{ROUTINES_SPEC_PATH} has no folder_title.")

    selected = [
        r for r in spec.get("routines", []) if not args.title or r["title"] in args.title
    ]
    missing = set(args.title or []) - {r["title"] for r in selected}
    if missing:
        sys.exit(f"Not in {ROUTINES_SPEC_PATH}: {', '.join(sorted(missing))}")
    unsynced = [r["title"] for r in selected if not r.get("hevy_id")]
    if unsynced:
        sys.exit(
            f"No hevy_id for {', '.join(unsynced)}. Create them with "
            "create-routines and run pull first."
        )

    bodies = []
    for routine_entry in selected:
        body = build_routine_body(routine_entry, None, mapping)
        del body["routine"]["folder_id"]
        bodies.append((routine_entry, body))

    if not args.apply:
        for _, body in bodies:
            print(json.dumps(body, indent=2))
        return

    api_key = get_api_key()
    folders = fetch_all_pages(
        api_key, "/v1/routine_folders", "routine_folders", page_size=10
    )
    folder = next((f for f in folders if f.get("title") == folder_title), None)
    if folder is None:
        sys.exit(f"No routine folder titled {folder_title!r} found on Hevy.")

    # Refuse up front if any target routine sits outside the managed folder.
    for routine_entry, body in bodies:
        hevy_id = routine_entry["hevy_id"]
        live = request("GET", f"/v1/routines/{hevy_id}", api_key).get("routine", {})
        if live.get("folder_id") != folder.get("id"):
            sys.exit(
                f"Refusing to update {routine_entry['title']!r} ({hevy_id}): "
                f"it is not in folder {folder_title!r}."
            )
        keep_logged_values(body, live, routine_entry)

    for routine_entry, body in bodies:
        request("PUT", f"/v1/routines/{routine_entry['hevy_id']}", api_key, json_body=body)
        print(f"Updated {routine_entry['title']!r}: id={routine_entry['hevy_id']}")
        time.sleep(1)


# ---------------------------------------------------------------------------
# subcommand: create-exercise
# ---------------------------------------------------------------------------

def cmd_create_exercise(args):
    templates = []
    if TEMPLATES_CACHE.is_file():
        templates = json.loads(TEMPLATES_CACHE.read_text())
    else:
        print(
            f"warning: {TEMPLATES_CACHE} not found, cannot check for existing "
            "templates with this title. Run `hevy.py templates` first.",
            file=sys.stderr,
        )

    for t in templates:
        if t.get("title", "").strip().lower() == args.title.strip().lower():
            print(
                f"A template titled {args.title!r} already exists (id={t.get('id')}).",
                file=sys.stderr,
            )
            sys.exit(1)

    other_muscles = [m.strip() for m in args.other.split(",") if m.strip()] if args.other else []

    api_key = get_api_key()
    result = request(
        "POST",
        "/v1/exercise_templates",
        api_key,
        json_body={
            "exercise": {
                "title": args.title,
                "exercise_type": args.type,
                "equipment_category": args.equipment,
                "muscle_group": args.muscle,
                "other_muscles": other_muscles,
            }
        },
    )
    exercise = result.get("exercise", result)
    if isinstance(exercise, list):
        exercise = exercise[0] if exercise else {}
    print(exercise.get("id"))


# ---------------------------------------------------------------------------
# subcommand: readme
# ---------------------------------------------------------------------------

def short_name(name):
    """Trims a full exercise title down to a short display name by cutting
    at the first ' (' or ' - '."""
    cut = len(name)
    for sep in (" (", " - "):
        idx = name.find(sep)
        if idx != -1:
            cut = min(cut, idx)
    return name[:cut].strip()


def is_working_set_exercise(name):
    lname = name.lower()
    return "dragonfly" not in lname and "stretch" not in lname


def format_reps(exercise):
    if exercise["kind"] == "duration":
        return f"{exercise.get('duration_seconds')} s"
    rep_range = exercise.get("rep_range")
    if rep_range:
        return f"{rep_range[0]}-{rep_range[1]}"
    return "-"


def format_rest(exercise):
    rest = exercise.get("rest_seconds")
    return f"{rest} s" if rest is not None else "-"


def working_sets(routine):
    return sum(
        ex["sets"]
        for ex in routine["exercises"]
        if is_working_set_exercise(ex["exercise"]) and ex.get("set_type") != "warmup"
    )


def render_routine_table(routine):
    lines = [f"### {routine['title']}", "", f"Working sets: {working_sets(routine)}", ""]
    lines.append("| # | Exercise | Sets | Reps | Rest |")
    lines.append("| --- | --- | --- | --- | --- |")
    for i, ex in enumerate(routine["exercises"], start=1):
        lines.append(
            f"| {i} | {ex['exercise']} | {ex['sets']} | {format_reps(ex)} | {format_rest(ex)} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_overview_table(spec):
    lines = ["| Day | Routine | Working sets | Exercises |", "| --- | --- | --- | --- |"]
    for routine in spec["routines"]:
        title = routine["title"]
        day = title.split("-", 1)[0]
        day = day if day.isdigit() else ""
        names = ", ".join(short_name(ex["exercise"]) for ex in routine["exercises"])
        lines.append(f"| {day} | {title} | {working_sets(routine)} | {names} |")
    return "\n".join(lines)


def render_split(spec):
    parts = [render_routine_table(routine) for routine in spec.get("routines", [])]
    parts.append("### Overview")
    parts.append("")
    parts.append(render_overview_table(spec))
    parts.append("")
    pull_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    parts.append(f"_Pulled from Hevy on {pull_date} UTC._")
    return "\n".join(parts)


def cmd_readme(args):
    spec = load_routines_spec()
    rendered = render_split(spec)

    text = README_PATH.read_text() if README_PATH.is_file() else ""

    if SPLIT_START in text and SPLIT_END in text:
        pre, rest = text.split(SPLIT_START, 1)
        _, post = rest.split(SPLIT_END, 1)
        new_text = f"{pre}{SPLIT_START}\n{rendered}\n{SPLIT_END}{post}"
    else:
        if text and not text.endswith("\n"):
            text += "\n"
        block = f"\n## Current split\n\n{SPLIT_START}\n{rendered}\n{SPLIT_END}\n"
        new_text = text + block

    README_PATH.write_text(new_text)
    print(f"Updated {README_PATH} between {SPLIT_START} and {SPLIT_END}.")


# ---------------------------------------------------------------------------
# argument parsing
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="hevy.py",
        description="Build Hevy routines from routines.json. Never issues DELETE.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("templates", help="Fetch and cache all exercise templates.")
    p.set_defaults(func=cmd_templates)

    p = sub.add_parser("folders", help="List routine folders.")
    p.set_defaults(func=cmd_folders)

    p = sub.add_parser("routines", help="List routines.")
    p.set_defaults(func=cmd_routines)

    p = sub.add_parser(
        "pull",
        help="Pull routines from the Hevy folder and regenerate routines.json/mapping.json.",
    )
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("match", help="Match routines.json exercises against cached templates.")
    p.set_defaults(func=cmd_match)

    p = sub.add_parser("create-folder", help="Create a routine folder.")
    p.add_argument("--title", required=True)
    p.set_defaults(func=cmd_create_folder)

    p = sub.add_parser("create-routines", help="Build (and optionally create) routines.")
    p.add_argument("--folder-id", required=True)
    p.add_argument("--apply", action="store_true", help="Actually POST the routines.")
    p.set_defaults(func=cmd_create_routines)

    p = sub.add_parser(
        "update-routines",
        help="Overwrite routines in the managed folder with their routines.json entries.",
    )
    p.add_argument(
        "--title", action="append", help="Only update this routine (repeatable)."
    )
    p.add_argument("--apply", action="store_true", help="Actually PUT the routines.")
    p.set_defaults(func=cmd_update_routines)

    p = sub.add_parser("create-exercise", help="Create a custom exercise template.")
    p.add_argument("--title", required=True)
    p.add_argument("--type", required=True, dest="type")
    p.add_argument("--equipment", required=True)
    p.add_argument("--muscle", required=True)
    p.add_argument("--other", default="", help="Comma-separated other muscle groups.")
    p.set_defaults(func=cmd_create_exercise)

    p = sub.add_parser(
        "readme", help="Render the current split from routines.json into README.md."
    )
    p.set_defaults(func=cmd_readme)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
