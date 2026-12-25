"""India labour-market context from PLFS (Periodic Labour Force Survey), pulled live with no key.

Source: MoSPI's open API, the same API the official eSankhyiki MCP server wraps
(https://github.com/nso-india/esankhyiki-mcp, mospi/client.py and swagger/swagger_user_plfs.yaml).
    /api/plfs/getFilterByIndicatorId   valid years, states and codes for one indicator
    /api/plfs/getData                  the estimate for one combination of filters

What PLFS is: an official household survey. It gives state and all-India estimates of unemployment,
labour force participation and average earnings. What it is not: live vacancies, or a salary benchmark
for a role or a city. PLFS has no city or district figures, and earnings are not split by occupation.
Every row this module returns carries its indicator, period, geography and the URL it came from.

Rules, the same as the rest of the kit:
  * Live or stop. A failed call, an error status or an empty result raises FetchError. No number is
    ever guessed, carried over from an old run, or read as zero.
  * Codes come from the API, never from this file. PLFS numbers states its own way (Karnataka is 13,
    Uttar Pradesh is 29), so states are matched by name against the live filter list.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import urllib.parse

from .net import FetchError, fetch_json

BASE = os.environ.get("MOSPI_API_URL", "https://api.mospi.gov.in").rstrip("/")
PORTAL = "https://esankhyiki.mospi.gov.in"
ANNUAL = 1
LFPR, UR, EARNINGS = 1, 3, 6
ALL_INDIA = 99

CAVEAT = ("Official PLFS survey estimates for a whole state or all of India, across all occupations. "
          "They are not live vacancies and not a salary benchmark for any role, company or city.")

# (label, indicator, filters). Urban and all genders throughout, because most software hiring is urban. [VWC choice]
# The weekly status is set per measure because PLFS publishes each table under one status only (checked live,
# Dec 2026): earnings and the 15+ rates under current weekly status (CWS), youth 15-29 under usual status (PS+SS).
STATUS = {1: "usual status (PS+SS)", 2: "current weekly status (CWS)"}
MEASURES = [
    ("Unemployment rate, age 15+", UR, {"age_code": 1, "weekly_status_code": 2}),
    ("Unemployment rate, age 15-29", UR, {"age_code": 2, "weekly_status_code": 1}),
    ("Labour force participation rate, age 15+", LFPR, {"age_code": 1, "weekly_status_code": 2}),
    ("Average monthly earnings, regular wage/salaried", EARNINGS, {"weekly_status_code": 2}),
]
COMMON = {"sector_code": 2, "gender_code": 3}
DESCRIBE = "urban, all genders"


def norm(name: str) -> str:
    """'Jammu & Kashmir' = 'jammu and kashmir' = 'Jammu-Kashmir'."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower().replace("&", "and"))


class Plfs:
    """One instance per run: each indicator's filter list is fetched once."""

    def __init__(self, get=None):
        self._get = get or fetch_json
        self._filters: dict[int, dict] = {}

    def _call(self, path: str, params: dict) -> tuple[dict, str]:
        url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
        d = self._get(url)
        if not isinstance(d, dict) or d.get("statusCode") is not True:
            why = d.get("msg") or d.get("error") if isinstance(d, dict) else "not a JSON object"
            raise FetchError(f"PLFS API error for {url}: {why}")
        return d, url

    def filters(self, indicator: int) -> dict:
        if indicator not in self._filters:
            d, _ = self._call("/api/plfs/getFilterByIndicatorId", {"indicator_code": indicator, "frequency_code": ANNUAL})
            if not isinstance(d.get("data"), dict) or not d["data"]:
                raise FetchError(f"PLFS returned no filters for indicator {indicator}")
            self._filters[indicator] = d["data"]
        return self._filters[indicator]

    def latest_year(self, indicator: int) -> str:
        """The newest calendar year, e.g. 'PLFS 2025'. Calendar years beat Agriculture Years (July-June) for recency."""
        years = [y.get("year", "") for y in self.filters(indicator).get("year", [])]
        cal = sorted((y for y in years if re.fullmatch(r"PLFS \d{4}", y)), reverse=True)
        if not cal:
            raise FetchError(f"PLFS lists no calendar year for indicator {indicator}")
        return cal[0]

    def state_code(self, indicator: int, name: str) -> tuple[int, str]:
        """Match a state or union territory by name. Returns (PLFS code, PLFS's own name)."""
        for s in self.filters(indicator).get("state", []):
            if norm(s.get("description", "")) == norm(name):
                return int(s["state_code"]), s["description"]
        raise ValueError(f"PLFS has no state or union territory named {name!r}")

    def value(self, indicator: int, year: str, state_code: int, **filters) -> dict:
        params = {"indicator_code": indicator, "frequency_code": ANNUAL, "year": year, "state_code": state_code,
                  **filters, "Format": "JSON", "limit": 10}
        d, url = self._call("/api/plfs/getData", params)
        rows = d.get("data") or []
        if len(rows) != 1:
            # "No Data Found" comes back as success with an empty list: that is not a zero, so stop.
            raise FetchError(f"PLFS returned {len(rows)} rows where one was expected ({url}): {d.get('msg', '')}")
        row = rows[0]
        try:
            value = float(row["value"])
        except (KeyError, TypeError, ValueError):
            raise FetchError(f"PLFS returned a value that isn't a number ({url}): {row.get('value')!r}") from None
        return {"value": value, "unit": row.get("unit", ""), "indicator": row.get("indicator", ""),
                "geo": row.get("state", ""), "year": row.get("year", year), "url": url}

    def context(self, states: list[str] | str | None = None) -> dict:
        """All-India plus each given state, for each measure in MEASURES, from the latest calendar year."""
        states = [states] if isinstance(states, str) else list(states or [])
        rows = []
        for label, ind, extra in MEASURES:
            year = self.latest_year(ind)
            # each column is labelled with the place that was asked for, not with the name the response carries
            geos = [(ALL_INDIA, "All India")] + [(self.state_code(ind, s)[0], s) for s in states]
            for code, geo in geos:
                r = self.value(ind, year, code, **COMMON, **extra)
                rows.append({"measure": label, "status": STATUS[extra["weekly_status_code"]], **r,
                             "geo": geo, "api_geo": r["geo"]})
        return {
            "source": "MoSPI, Periodic Labour Force Survey (PLFS), annual estimates, live API",
            "portal": PORTAL,
            "api": BASE,
            "states": states,
            "basis": DESCRIBE,
            "rows": rows,
            "retrieved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "caveat": CAVEAT,
        }


def fmt_value(r: dict) -> str:
    if r["unit"] == "%":
        return f"{r['value']:.1f}%"
    if "₹" in r["unit"] or "rs" in r["unit"].lower():
        return f"₹{r['value']:,.0f} / month"
    return f"{r['value']} {r['unit']}".strip()


def report_lines(ctx: dict) -> list[str]:
    """Markdown block for a report: one row per measure, every figure with its period."""
    geos = list(dict.fromkeys(r["geo"] for r in ctx["rows"]))
    L = [f"India labour-market context (live PLFS, {ctx['basis']}):", "",
         "| Measure | " + " | ".join(geos) + " | Period |", "|---" * (len(geos) + 2) + "|"]
    for m in dict.fromkeys(r["measure"] for r in ctx["rows"]):
        cells = {r["geo"]: r for r in ctx["rows"] if r["measure"] == m}
        first = next(iter(cells.values()))
        L.append(f"| {m} ({first['status']}) | " + " | ".join(fmt_value(cells[g]) if g in cells else "n/a" for g in geos)
                 + f" | {first['year']} |")
    L += ["", f"Source: {ctx['source']} ({ctx['portal']}), retrieved {ctx['retrieved_at']}. {ctx['caveat']}"]
    return L
