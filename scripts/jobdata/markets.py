"""Which job market a run scores against: `--market us` (the default) or `--market in`.

One small table and one function, on purpose. Everything that differs by market goes through here, so the
scorers don't grow `if india:` branches, and a new market (issue #3 proposes `eu`) is one more entry.

            us (default)                          in
skills      O*NET Technology Skills, live         the same O*NET list, ranked by your saved India postings
                                                  (no Indian source publishes skills per occupation; see
                                                  references/india-sources.md)
outlook     BLS Employment Projections, live      MoSPI PLFS state context, live (not role-specific)
location    not used                              a city, region or state, resolved by jobdata/regions.py
offer       templates/offer-matrix.md             templates/offer-matrix-in.md (CTC, fixed vs variable)
"""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT = "us"


@dataclass(frozen=True)
class Market:
    code: str
    name: str
    skills_source: str
    outlook_source: str
    offer_template: str
    takes_location: bool = False


MARKETS = {
    "us": Market("us", "United States", "O*NET Technology Skills", "BLS Employment Projections",
                 "templates/offer-matrix.md"),
    "in": Market("in", "India", "O*NET Technology Skills (a US taxonomy), ranked by your saved India postings",
                 "MoSPI PLFS (state and all-India labour-market context)", "templates/offer-matrix-in.md",
                 takes_location=True),
}
ALIASES = {"usa": "us", "united states": "us", "india": "in", "ind": "in"}


def get(code: str | None) -> Market:
    key = (code or DEFAULT).strip().lower()
    key = ALIASES.get(key, key)
    if key not in MARKETS:
        raise ValueError(f"Unknown market {code!r}. Choose one of: " + ", ".join(
            f"{k} ({m.name}{', default' if k == DEFAULT else ''})" for k, m in MARKETS.items()))
    return MARKETS[key]


def place(market: Market, location: str | None) -> dict | None:
    """Check --location against the market before any pull. Returns the resolved place, or None without a location.

    Raises ValueError for a location in a market that doesn't take one, or a place that can't be resolved.
    """
    if not location:
        return None
    if not market.takes_location:
        raise ValueError(f"--location is only used with --market in (this run is --market {market.code})")
    from . import regions
    return regions.resolve(location)


def role_outlook(market: Market, onet_code: str, *, bls=None) -> dict | None:
    """The occupation's own outlook, or None where the market's official source has none.

    us: the BLS Employment Projections row (10-year growth, annual openings, median wage, source).
    in: None. PLFS has no occupation-level outlook; see place_context().
    Raises FetchError when the live pull fails.
    """
    if market.code == "us":
        from . import bls as bls_mod
        return (bls or bls_mod.Bls()).projections(onet_code)
    if market.code == "in":
        return None
    raise ValueError(f"No outlook source for market {market.code!r}")


def place_context(market: Market, location: str | None = None, *, plfs=None) -> dict | None:
    """Labour-market context for a place, or None where the market's outlook is per occupation (us).

    in: PLFS unemployment, participation and earnings for all of India plus the state(s) of `location`.
        Context for the place, not a forecast for the role. Raises FetchError when the live pull fails.
    """
    if market.code == "us":
        return None
    if market.code == "in":
        from . import plfs as plfs_mod
        where = place(market, location) or {"input": None, "city": None, "region": None, "states": [], "remote": False}
        ctx = (plfs or plfs_mod.Plfs()).context(where["states"])
        return {"kind": "plfs", "location": where, **ctx}
    raise ValueError(f"No outlook source for market {market.code!r}")


def outlook(market: Market, onet_code: str, location: str | None = None, *, bls=None, plfs=None) -> dict:
    """The outlook block for a resume report: the role's outlook where the market has one, else the place's context.

    us: BLS 10-year growth and openings for the occupation (unchanged from before markets existed).
    in: the PLFS block from place_context().
    """
    o = role_outlook(market, onet_code, bls=bls)
    if o is not None:
        return {"growth_pct_10yr": o.get("growth_pct_10yr"),
                "annual_openings_thousands": o.get("annual_openings_thousands"), "source": o.get("source")}
    return place_context(market, location, plfs=plfs)
