"""Patent connector: EPO Open Patent Services (§2.5, §4.5.2).

Patents sit one step earlier than GitHub on the maturity curve: a published
application is a dated, attributable statement that a named company has put
money behind a technology, typically 18 months before it shows up in a
product. EPO OPS covers worldwide publications (EP, WO, US, CN and the rest
through DOCDB), so one source gives the international picture.

Two passes run per refresh:

* **Market pass** — each taxonomy technology term as a title/abstract phrase
  (`ta="…"`). This is the signal pass: who is filing on the technology now.
* **Orange pass** — `pa=orange` restricted to each technology's curated CPC
  subset (config/taxonomy/technologies.yaml). This is Orange's own filing
  activity, the input §2.5 names for the `technology_ownership` weight. Items
  carry `orange_applicant: true` and the technology id.

Probed on 2026-11-30:

* `pa=orange` is a word match: of 100 hits since 2025, 65 were Orange [FR]
  and the rest were orange-juice, "Orange Electronic" and "Woodward L'Orange"
  filings. Applicants are therefore filtered here against `orange_applicants`.
* A "/" inside a phrase ("Private 5G / LTE") makes OPS answer HTTP 500 —
  which the session retries three times — so terms are cleaned first.
* The search quota is "search=green:5": five searches a minute, hence the
  12.5 s pacing in config/sources.yaml.
* Access tokens last 20 minutes; a two-pass refresh takes longer, so the
  token is renewed before it expires.

Credentials: `EPO_OPS_KEY` and `EPO_OPS_SECRET` (consumer key and secret of
the OPS application). Without them the source skips itself with a warning.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import re
import time
from typing import Any, Iterator

from .base import CollectedItem, Connector, clean_text, parse_date, register

log = logging.getLogger(__name__)

#: Renew the token this long after issue (OPS tokens last 1,200 s).
TOKEN_LIFETIME_S = 15 * 60

#: Applicant names (EPODOC form, upper case) that are Orange itself.
DEFAULT_ORANGE_APPLICANTS = ["ORANGE [FR]", "ORANGE", "ORANGE SA [FR]", "ORANGE SA",
                             "ORANGE BUSINESS SERVICES [FR]", "ORANGE BUSINESS SERVICES"]

_PAREN_RE = re.compile(r"\([^)]*\)")
_APPLICANT_COUNTRY_RE = re.compile(r"\[([A-Z]{2})\]\s*$")


def phrase(term: str) -> str:
    """A taxonomy term as an OPS-safe phrase, or "" when nothing usable is left.

    "Private 5G / LTE" becomes "Private 5G": the part before a slash is the
    label proper, and the slash itself is what makes OPS fail.
    """
    text = _PAREN_RE.sub(" ", term).split("/")[0]
    text = re.sub(r'["\\<>=]', " ", text)
    return " ".join(text.split())


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _text(node: Any) -> str:
    if isinstance(node, dict):
        return str(node.get("$") or "")
    return str(node or "")


#: Languages the classifier and the relevance gate read (config lexicon).
READABLE_LANGUAGES = ("en", "fr", "de", "es", "it", "nl")


def _pick(nodes: Any) -> tuple[str, str]:
    """(text, language) of a multilingual field: English, else another
    readable language, else ("", "") — a Korean abstract under an English
    title helps nobody downstream."""
    nodes = [n for n in _as_list(nodes) if isinstance(n, dict)]
    for lang in READABLE_LANGUAGES:
        for node in nodes:
            if node.get("@lang") == lang:
                text = _text(node) if "p" not in node else " ".join(_text(p) for p in _as_list(node["p"]))
                if text.strip():
                    return text, lang
    return "", ""


@register("patents")
class EpoOpsPatentsConnector(Connector):
    default_tier = 1
    AUTH_URL = "https://ops.epo.org/3.2/auth/accesstoken"
    SEARCH_URL = "https://ops.epo.org/3.2/rest-services/published-data/search/biblio"

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._token = ""
        self._token_at = 0.0

    # -- auth ------------------------------------------------------------------

    def _bearer(self) -> str:
        if self._token and time.monotonic() - self._token_at < TOKEN_LIFETIME_S:
            return self._token
        resp = self.post(self.params.get("auth_url", self.AUTH_URL),
                         data={"grant_type": "client_credentials"},
                         auth=(os.getenv("EPO_OPS_KEY", ""), os.getenv("EPO_OPS_SECRET", "")))
        try:
            self._token = resp.json()["access_token"] if resp is not None else ""
        except (ValueError, KeyError):
            self._token = ""
        self._token_at = time.monotonic()
        if not self._token:
            log.error("EPO OPS authentication failed — check EPO_OPS_KEY / EPO_OPS_SECRET")
        return self._token

    def _search(self, query: str, size: int) -> tuple[int, list[dict[str, Any]]]:
        """(total hits, exchange-documents) for one CQL query."""
        token = self._bearer()
        if not token:
            return 0, []
        resp = self.get(self.params.get("endpoint", self.SEARCH_URL),
                        params={"q": query, "Range": f"1-{max(1, min(size, 100))}"},
                        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                        allow_status=(404,))
        # OPS answers a search with no hits with 404 (SERVER.EntityNotFound).
        # Counted as a failure, two empty searches tripped the circuit breaker
        # and ended the source for the refresh (first live run, 2026-11-30).
        if resp is None or resp.status_code == 404:
            return 0, []
        try:
            search = resp.json()["ops:world-patent-data"]["ops:biblio-search"]
        except (ValueError, KeyError):
            log.warning("EPO OPS returned an unexpected body for %r", query)
            return 0, []
        total = int(search.get("@total-result-count") or 0)
        docs = _as_list((search.get("ops:search-result") or {}).get("exchange-documents"))
        return total, [d.get("exchange-document") or {} for d in docs]

    # -- collection ------------------------------------------------------------

    def collect(self, reference_date: dt.date, since_days: int) -> Iterator[CollectedItem]:
        if not (os.getenv("EPO_OPS_KEY") and os.getenv("EPO_OPS_SECRET")):
            log.warning("patents is enabled but EPO_OPS_KEY / EPO_OPS_SECRET are unset — skipping")
            return

        seen_families: set[str] = set()

        # Orange first: a patent both passes find keeps its Orange tag.
        owners = {a.upper() for a in self.params.get("orange_applicants") or DEFAULT_ORANGE_APPLICANTS}
        window = int(self.params.get("since_days", since_days))
        own_window = int(self.params.get("orange_since_days", window))
        own_start = (reference_date - dt.timedelta(days=own_window)).strftime("%Y%m%d")
        own_size = int(self.params.get("orange_results_per_query", 100))
        for group in self.params.get("cpc_groups") or []:
            codes = " or ".join(f"cpc={code}" for code in group.get("cpc") or [])
            if not codes:
                continue
            total, docs = self._search(f"pa=orange and ({codes}) and pd>={own_start}", own_size)
            for doc in docs:
                if not owners & set(self._applicants(doc)):
                    continue   # an orange-juice company, not Orange
                item = self._to_item(doc, reference_date, own_window, seen_families, {
                    "pass": "orange", "orange_applicant": True,
                    "technology": group.get("technology") or group.get("label"),
                    "cpc_group": group.get("cpc"),
                })
                if item is not None:
                    yield item

        start = (reference_date - dt.timedelta(days=window)).strftime("%Y%m%d")
        size = int(self.params.get("results_per_query", 25))
        for term in self.params.get("queries") or []:
            text = phrase(str(term))
            if len(text) < 4:
                continue
            total, docs = self._search(f'ta="{text}" and pd>={start}', size)
            for doc in docs:
                item = self._to_item(doc, reference_date, window, seen_families,
                                     {"query": term, "query_total": total, "pass": "market"})
                if item is not None:
                    yield item

    @staticmethod
    def _applicants(doc: dict[str, Any]) -> list[str]:
        applicants = _as_list(((doc.get("bibliographic-data") or {}).get("parties") or {})
                              .get("applicants", {}).get("applicant"))
        return [_text((a.get("applicant-name") or {}).get("name")).upper().strip()
                for a in applicants if a.get("@data-format") == "epodoc"]

    def _to_item(self, doc: dict[str, Any], reference_date: dt.date, window: int,
                 seen_families: set[str], extra: dict[str, Any]) -> CollectedItem | None:
        # The same invention is published as WO, EP, US…: keep one per family.
        family = str(doc.get("@family-id") or "")
        if family and family in seen_families:
            return None

        biblio = doc.get("bibliographic-data") or {}
        ids = _as_list((biblio.get("publication-reference") or {}).get("document-id"))
        docdb = next((i for i in ids if i.get("@document-id-type") == "docdb"), ids[0] if ids else {})
        country, number, kind = (_text(docdb.get(k)) for k in ("country", "doc-number", "kind"))
        published = parse_date(_text(docdb.get("date")))
        title, title_lang = _pick(biblio.get("invention-title"))
        title = clean_text(title)
        if not number or not title or not self.in_window(published, reference_date, window):
            return None
        if family:
            seen_families.add(family)

        applicants = self._applicants(doc)
        publication = f"{country}{number}{kind}"
        abstract, abstract_lang = _pick(doc.get("abstract"))
        abstract = clean_text(abstract)
        if abstract_lang != title_lang:
            abstract = ""   # keep each item in one language; the title alone will do
        cpc = sorted({
            f"{_text(c.get('section'))}{_text(c.get('class'))}{_text(c.get('subclass'))}"
            f"{_text(c.get('main-group'))}/{_text(c.get('subgroup'))}"
            for c in _as_list((biblio.get("patent-classifications") or {}).get("patent-classification"))
        })
        holder = _APPLICANT_COUNTRY_RE.sub("", applicants[0]).strip() if applicants else "EPO OPS"
        countries = [m.group(1) for a in applicants if (m := _APPLICANT_COUNTRY_RE.search(a))]

        return CollectedItem(
            source_id=self.source_id,
            url=f"https://worldwide.espacenet.com/patent/search?q=pn%3D{publication}",
            title=f"Patent {publication}: {title.capitalize() if title.isupper() else title}",
            published_at=published,
            extract=self.clip(f"Applicant: {holder}. {abstract or title}"),
            publisher=holder.title(),
            language=title_lang,
            geographies=self.geographies_for(countries[:3]),
            signal_type_hint="technology_maturity",
            attributes={
                "publication": publication,
                "family_id": family,
                "applicants": applicants,
                "cpc": cpc[:12],
                **extra,
            },
            payload={"publication": publication, "family_id": family},
        )
