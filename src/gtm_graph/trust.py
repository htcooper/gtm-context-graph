"""Where a fact came from limits how much it can be trusted.

Confidence is written by the extraction model, and a web page can claim to be
"official" in its own text. So the top trust tier is reserved for sources we
can recognize from the URL alone: the company's own domain, or an SEC filing.
Everything else is capped just below that tier, whatever the model says.
"""

import re
from urllib.parse import urlsplit

OFFICIAL_CAP_EXEMPT_HOSTS = ("sec.gov",)
NON_OFFICIAL_MAX = 0.7


def _compact(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def is_official_source(url: str, company: str) -> bool:
    """True for the company's own domain or an SEC filing.

    Matches the registered domain label only (engineering.ramp.com -> 'ramp'),
    so a third-party subdomain like ramp.substack.com doesn't count. Companies
    whose domain differs from their name (Oscar Health is hioscar.com) are
    treated as non-official: the safe direction to be wrong in.
    """
    host = (urlsplit(url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in OFFICIAL_CAP_EXEMPT_HOSTS):
        return True
    labels = host.split(".")
    if len(labels) < 2:
        return False
    target = _compact(company)
    first_word = _compact(company.split()[0]) if company.split() else ""
    return labels[-2] in {target, first_word} and bool(labels[-2])


def cap_confidence(confidence: float, url: str, company: str) -> float:
    if is_official_source(url, company):
        return confidence
    return min(confidence, NON_OFFICIAL_MAX)
