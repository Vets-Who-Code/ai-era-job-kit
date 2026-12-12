"""India locations: resolve what people and postings write ("Bangalore", "Gurgaon", "Delhi NCR", "Remote")
to a canonical city, its metro region and the state(s) PLFS can report on.

The data lives in data/in_regions.json, not in code, so adding a city is a one-line data change.
PLFS reports on states and union territories, never cities, so a city only ever selects its state.
A region that spans states (Delhi NCR covers Delhi, Haryana and Uttar Pradesh) selects all of them.
"""

from __future__ import annotations

import json
import pathlib
import re
from functools import lru_cache

DATA = pathlib.Path(__file__).resolve().parent / "data" / "in_regions.json"


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower().replace("&", " and ")).strip()


@lru_cache(maxsize=1)
def _index() -> dict:
    d = json.loads(DATA.read_text(encoding="utf-8"))
    cities, regions, states = {}, {}, {}
    for st in d["states"]:
        states[_key(st)] = st
    for st, aliases in d.get("state_aliases", {}).items():
        for a in aliases:
            states[_key(a)] = st
    for c in d["cities"]:
        for name in [c["name"], *c.get("aliases", [])]:
            cities[_key(name)] = c
        if c.get("region"):
            regions.setdefault(c["region"], []).append(c)
    region_alias = {_key(a): r for r, aliases in d.get("region_aliases", {}).items() for a in [r, *aliases]}
    return {"cities": cities, "regions": regions, "region_alias": region_alias, "states": states,
            "remote": {_key(t) for t in d.get("remote_terms", [])},
            "nationwide": {_key(t) for t in d.get("nationwide_terms", [])}}


def resolve(text: str) -> dict:
    """Return {"input", "city", "region", "states": [...], "remote": bool}.

    Reads "City", "City, State", "City / Remote", "Hybrid - Pune" and the like: the first part that names a
    city wins, then a region, then a state. "Remote" or "Pan India" alone means all of India (states is empty);
    remote is True only for remote or work-from-home wording.
    Raises ValueError for a place it doesn't know, rather than guessing one.
    """
    ix = _index()
    parts = [_key(p) for p in re.split(r"[,/|;()]| - | or ", text or "")]
    parts = [re.sub(r"^(?:hybrid|onsite|on site|in office|office)\s*", "", p).strip() for p in parts]
    parts = [p for p in parts if p]
    remote = any(p in ix["remote"] or p.endswith(" remote") or p.startswith("remote ") for p in parts)
    out = {"input": text, "city": None, "region": None, "states": [], "remote": remote}
    for p in parts:
        if p in ix["cities"]:
            c = ix["cities"][p]
            return {**out, "city": c["name"], "region": c.get("region"), "states": [c["state"]]}
    for p in parts:
        if p in ix["region_alias"]:
            r = ix["region_alias"][p]
            return {**out, "region": r, "states": list(dict.fromkeys(c["state"] for c in ix["regions"][r]))}
    for p in parts:
        if p in ix["states"]:
            return {**out, "states": [ix["states"][p]]}
    if remote or any(p in ix["nationwide"] for p in parts):
        return out
    raise ValueError(f"Unknown India location {text!r}. Give a city (e.g. Bengaluru), a state (e.g. Karnataka), "
                     f"a region (Delhi NCR) or Remote. Cities are listed in {DATA.name}.")


def same_place(a: str, b: str) -> bool:
    """True when two location strings name the same city ("Bangalore" vs "Bengaluru, Karnataka, India")."""
    try:
        ra, rb = resolve(a), resolve(b)
    except ValueError:
        return False
    if ra["city"] or rb["city"]:
        return ra["city"] == rb["city"]
    return bool(ra["states"]) and ra["states"] == rb["states"]
