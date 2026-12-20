"""ESCO occupations and skills, pulled live from the EU web-service API (no key today).

ESCO (European Skills, Competences, Qualifications and Occupations) is the EU's
multilingual list of occupations and the skills each one needs. EU mode uses it
in place of O*NET to name the occupation and add its skills to the vocabulary.

Endpoints used (https://ec.europa.eu/esco/api):
  /search               free-text search, type=occupation, full=true so each
                        result carries its alternative labels
  /resource/occupation  one occupation by URI, with _links.hasEssentialSkill
                        and _links.hasOptionalSkill

The data version is pinned to v1.2.1 (ESCO_VERSION overrides it; an empty value keeps
the pin). Without a pin the API serves its current default, which changes the results:
unpinned, "frontend developer" gave 480 hits on 9 Dec 2026 and 439 on 11 Dec.

ESCO has announced a move to an OpenAPI service that will require an API key, with
no date yet. Every request goes through _get(), so a key is added in one place.

ESCO has no demand signal (nothing like O*NET's hot or in-demand flags), so EU mode
needs job postings to weight skills.
"""

from __future__ import annotations

import os
import re
import urllib.parse

from .net import FetchError, fetch_json

BASE = "https://ec.europa.eu/esco/api"
DEFAULT_VERSION = "v1.2.1"
LANGUAGE = "en"
OCCUPATION_URI = "http://data.europa.eu/esco/occupation/"  # prefix of every occupation URI
PORTAL = "https://esco.ec.europa.eu/en/classification/occupation?uri={uri}"


def _squash(text: str) -> str:
    """Compare names without case, spaces or hyphens: "Front-End" = "frontend" = "front end".

    Only those go. Any other character can change the role ("C&I engineer" is not
    "CI engineer", "C++ developer" is not "C developer"), so it must match as typed.
    """
    return re.sub(r"[\s\-\u2010\u2011]", "", text.lower())


def _abbreviations(label: str) -> list[str]:
    """The abbreviations in a label: "UI developer" -> ["ui"], "C&I engineer" -> ["ci"]."""
    found = re.findall(r"(?<![A-Za-z])[A-Z][A-Z&]{1,4}(?![A-Za-z])", label)
    return [re.sub(r"[^a-z]", "", a.lower()) for a in found]


def _spells(abbr: str, title: str) -> bool:
    """True if consecutive words of title start with the letters of abbr.

    "user interface developer" spells "ui"; "animal artificial insemination technician"
    and "artificial intelligence engineer" both spell "ai". "and" is skipped.
    """
    words = [w for w in re.findall(r"[a-z]+", title.lower()) if w != "and"]
    n = len(abbr)
    return any("".join(w[0] for w in words[i:i + n]) == abbr for i in range(len(words) - n + 1))


# Job nouns that say little about the lane: "frontend engineer" shares only "engineer"
# with instrumentation engineer, so that is no reason to suggest it.
GENERIC = {"engineer", "engineers", "developer", "developers", "programmer", "specialist",
           "technician", "designer", "consultant", "manager", "officer", "assistant", "worker"}


def _words(text: str) -> set[str]:
    """The lower-case words of text: "Front End Developer" -> {"front", "end", "developer"}."""
    return set(re.findall(r"[a-z0-9+#.]+", text.lower()))


def _text(value) -> str:
    """The string, stripped, or "" for anything else (None, a number, a list)."""
    return value.strip() if isinstance(value, str) else ""


class RoleRefused(Exception):
    """The role does not name exactly one ESCO occupation. Not a data failure: the user
    picks one of the candidates and reruns."""

    def __init__(self, message: str, candidates: list[str]):
        super().__init__(message)
        self.candidates = candidates


class Esco:
    """Same interface as Onet: version, search, title, technology_skills.

    An occupation is identified by its ESCO URI where O*NET uses a SOC code. To pick the
    occupation for a role, call match(): unlike search(role, limit=1) it refuses ties.
    """

    def __init__(self, version: str | None = None):
        forced = (version or os.environ.get("ESCO_VERSION") or "").strip()
        self.version = forced or DEFAULT_VERSION
        self._cache: dict[str, dict] = {}  # occupation URI -> /resource/occupation JSON

    def _get(self, path: str, **params) -> dict:
        """GET one ESCO endpoint and return the parsed JSON.

        The only place that talks to the network: language and the pinned version are
        added to every call here (and an API key will be, once ESCO requires one).
        Raises FetchError when the pull fails or the answer is not a JSON object.
        """
        query = {**params, "language": LANGUAGE, "selectedVersion": self.version}
        url = f"{BASE}{path}?{urllib.parse.urlencode(query)}"
        data = fetch_json(url)
        if not isinstance(data, dict):
            raise FetchError(f"Unusable ESCO answer from {path}: expected a JSON object")
        return data

    def _results(self, data: dict, query: str) -> list[dict]:
        """The search hits, each checked for what _rank() and _refusal() read.

        Valid JSON can still be unusable (an error object, a hit without a URI). That is
        a data failure and must stop the run, not pass for "no occupation matches".
        """
        def bad(why):
            return FetchError(f'Unusable ESCO search answer for "{query}" ({self.version}): {why}')

        embedded = data.get("_embedded", {"results": []})
        results = embedded.get("results") if isinstance(embedded, dict) else None
        if not isinstance(results, list):
            raise bad("_embedded.results is not a list")
        if not results:
            if data.get("total") == 0:
                return []  # ESCO found nothing: a real empty result
            raise bad(f"no results on the page but total is {data.get('total')!r}, not 0")
        hits = []
        for i, r in enumerate(results):
            if not isinstance(r, dict):
                raise bad(f"result {i} is not an object")
            uri = _text(r.get("uri"))
            labels = r.get("preferredLabel") if isinstance(r.get("preferredLabel"), dict) else {}
            title = _text(r.get("title")) or _text(labels.get(LANGUAGE))
            if not uri.startswith(OCCUPATION_URI) or len(uri) == len(OCCUPATION_URI):
                raise bad(f"result {i} has no occupation URI (got {uri!r})")
            if not title:
                raise bad(f"result {i} has no English title")
            alt = r.get("alternativeLabel", {})
            alts = alt.get(LANGUAGE, []) if isinstance(alt, dict) else None
            if not isinstance(alts, list) or not all(isinstance(a, str) for a in alts):
                raise bad(f"result {i} ({title}) has unreadable alternative labels")
            hits.append({"uri": uri, "title": title, "alts": alts})
        return hits

    # -- occupations ---------------------------------------------------------
    def search(self, query: str, limit: int = 8) -> list[dict]:
        """Occupations that carry the role as their title or an English alternative label.

        ESCO's own ranking is loose ("frontend developer" puts property developer first,
        through "land developer"), so only named matches are kept, best first. Use match()
        to pick the one occupation to score against: it refuses instead of guessing.
        An alternative label with an abbreviation counts unless it has two meanings (_clear).
        """
        return self._rank(query)[0][:limit]

    def match(self, role: str) -> dict:
        """The one occupation named by role, or RoleRefused with candidates to choose from.

        Refuses when nothing carries the name (see _refusal for the candidates) and when
        several occupations share the best score ("personal assistant" is a label of
        executive assistant, secretary and medical administrative assistant). Scoring a
        CV against a lane the user never meant is worse than asking for a narrower role.
        A title match (10) beats label matches (9), so it is not a tie.
        """
        ranked, hits = self._rank(role)
        if not ranked:
            raise self._refusal(role, hits)
        tied = [h for h in ranked if h["match"] == ranked[0]["match"]]
        if len(tied) > 1:
            raise RoleRefused(f'"{role}" names {len(tied)} ESCO occupations.',
                              [h["title"] for h in tied])
        return ranked[0]

    def _refusal(self, role: str, hits: list[dict]) -> RoleRefused:
        """Why no occupation carries the role, with candidates a user can act on.

        ESCO's own top titles are no help ("frontend engineer" gets instrumentation and
        transport engineers), so, in order:
          1. the role is an abbreviated label with two meanings: name both;
          2. ESCO says "developer" where job ads say "engineer", or the reverse: if the
             swapped role names an occupation, suggest it (one more request);
          3. otherwise, ESCO results that share a word with the role besides the job noun.
        Only suggestions: the user still picks, nothing is scored on a guess.
        """
        wanted = _squash(role)
        for h in hits:
            for label in h["alts"]:
                if wanted not in (_squash(label), _squash(label) + "s"):
                    continue
                for abbr in _abbreviations(label):
                    meanings = [x["title"] for x in hits if _spells(abbr, x["title"])]
                    if len(meanings) > 1:
                        return RoleRefused(f'"{role}" is ambiguous in ESCO: {abbr.upper()} can mean '
                                           + " or ".join(meanings) + ".", meanings)
        swapped = re.sub(r"\b(engineer|developer)(s?)\b",
                         lambda m: ("developer" if m[1] == "engineer" else "engineer") + m[2],
                         role, flags=re.I)
        if swapped != role:
            named = self._rank(swapped)[0]
            if named:
                return RoleRefused(f'No ESCO occupation is named "{role}". ESCO names "{swapped}".',
                                   [h["title"] for h in named])
        own = _words(role) - GENERIC
        near = [h["title"] for h in hits if own & _words(" ".join([h["title"], *h["alts"]]))]
        return RoleRefused(f'No ESCO occupation is named "{role}".', near[:5])

    def _rank(self, query: str) -> tuple[list[dict], list[dict]]:
        """(named matches best first, every hit ESCO returned in its own order)."""
        wanted = _squash(query)
        if not wanted:
            return [], []
        # ESCO's text search sees the words, so hyphens become spaces before it does:
        # "Front-End Developer" is asked as "front end developer". A glued word
        # ("frontenddeveloper") cannot be split back and may find nothing.
        text = " ".join(re.sub(r"[\-\u2010\u2011]", " ", query).split())
        data = self._get("/search", text=text, type="occupation", full="true", limit=10)
        hits = self._results(data, text)
        titles = [h["title"] for h in hits]
        ranked = []
        for h in hits:
            title = h["title"]
            alts = [a for a in h["alts"] if self._clear(a, title, titles)]
            if wanted in (_squash(title), _squash(title) + "s"):
                score = 10.0  # the role is the occupation's own name
            elif any(wanted in (_squash(a), _squash(a) + "s") for a in alts):
                score = 9.0   # the role is one of its other names
            else:
                continue
            ranked.append({"code": h["uri"], "title": title, "match": score,
                           "url": PORTAL.format(uri=h["uri"])})
        ranked.sort(key=lambda h: -h["match"])  # stable: ties keep ESCO's order
        return ranked, hits

    @staticmethod
    def _clear(label: str, title: str, titles: list[str]) -> bool:
        """An abbreviated label is a name unless another result's title spells it out.

        "C&I engineer" of instrumentation engineer counts: no other result spells C&I.
        "AI engineer" of animal artificial insemination technician does not when
        artificial intelligence engineer is also in the results: "AI" means two jobs
        there, so refuse rather than pick one. The label's own title need not spell it.
        """
        for abbr in _abbreviations(label):
            if sum(_spells(abbr, t) for t in titles) - _spells(abbr, title) > 0:
                return False
        return True

    def _occupation(self, uri: str) -> dict:
        """One occupation, fetched once: title() and technology_skills() share it."""
        if not isinstance(uri, str) or not uri.startswith(OCCUPATION_URI) or uri == OCCUPATION_URI:
            raise FetchError(f"Not an ESCO occupation URI: {uri!r}")
        if uri not in self._cache:
            self._cache[uri] = self._get("/resource/occupation", uri=uri)
        return self._cache[uri]

    def title(self, uri: str) -> str:
        occ = self._occupation(uri)
        labels = occ.get("preferredLabel") if isinstance(occ.get("preferredLabel"), dict) else {}
        name = _text(occ.get("title")) or _text(labels.get(LANGUAGE))
        if not name:
            raise FetchError(f"ESCO occupation {uri} has no English title in {self.version}")
        return name

    # -- skills --------------------------------------------------------------
    def technology_skills(self, uri: str) -> list[dict]:
        """Essential and optional skills, in the shape Onet.technology_skills returns.

        ESCO has no hot or in-demand flags, so both are False: demand comes from the
        postings. category says how ESCO links the skill, e.g. "essential knowledge"
        or "optional skill".
        """
        def bad(why):
            return FetchError(f"Unusable ESCO occupation {uri} ({self.version}): {why}")

        links = self._occupation(uri).get("_links", {})
        if not isinstance(links, dict):
            raise bad("_links is not an object")
        out = []
        for relation, key in (("essential", "hasEssentialSkill"), ("optional", "hasOptionalSkill")):
            items = links.get(key, [])
            if not isinstance(items, list):
                raise bad(f"{key} is not a list")
            for i, s in enumerate(items):
                name = _text(s.get("title")) if isinstance(s, dict) else ""
                if not name:
                    raise bad(f"{key}[{i}] has no skill title")
                kind = _text(s.get("skillType")).rsplit("/", 1)[-1]
                out.append({
                    "skill": name,
                    "category": f"{relation} {kind}".strip(),
                    "hot": False,
                    "in_demand": False,
                })
        if not out:
            raise FetchError(f"No ESCO skills listed for {uri} in {self.version}")
        return out
