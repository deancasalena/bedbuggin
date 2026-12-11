"""Read an apartment listing link and pull out what the demo form needs.

    from_url("https://www.zillow.com/homedetails/640-Eddy-St-APT-5-San-Francisco-CA-94109/…")
      -> {"found": True, "address": "640 Eddy St, San Francisco, CA 94109", "asking_rent": 2300,
          "bedrooms": 0, "bathrooms": 1, "missing": [], "read_from": ["page", "link"]}

Used only by the local demo server (`GET /api/listing`), never by the deployed agent.
Three sources, cheapest first:
  1. the link itself: many listing sites put the street address in the URL;
  2. the page's HTML, fetched directly (its JSON-LD, title and text);
  3. Exa's page reader, when the site refuses a direct fetch and EXA_API_KEY is set.
     That is one small paid Exa call outside the purchase ledger.
Whatever is missing, the person fills in by hand: the page never runs a check from a link alone.
"""

import html as html_lib
import ipaddress
import json
import os
import re
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

FIELDS = ("address", "asking_rent", "bedrooms", "bathrooms")
_SUFFIX = r"(?:st|street|ave|avenue|blvd|boulevard|dr|drive|rd|road|way|pl|place|ct|court|ln|lane|ter|terrace|aly|alley|pkwy|hwy|cir|sq|row|walk)"
_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"


def from_slug(url: str) -> str | None:
    """The street address, when the link carries one: …/640-Eddy-St-APT-5-San-Francisco-CA-94109/…"""
    path = unquote(urlparse(url).path)
    for seg in [s for s in path.split("/") if s]:
        m = re.match(rf"^(\d{{1,6}})-((?:[a-z0-9]+-){{1,4}}?)({_SUFFIX})(?=-|$)(.*)$", seg, re.I)
        if not m:
            continue
        street = " ".join(w.capitalize() for w in (m[2] + m[3]).split("-") if w)
        zip_code = re.search(r"(?<!\d)(9\d{4})(?!\d)", m[4]) or re.search(r"(?<!\d)(9\d{4})(?!\d)", path)
        return f"{m[1]} {street}, San Francisco, CA" + (f" {zip_code[1]}" if zip_code else "")
    return None


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _number(v: Any) -> float | None:
    try:
        n = float(str(v).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None
    return n if n == n else None


def parse(page: str) -> dict[str, Any]:
    """Address, rent, bedrooms and bathrooms out of a listing page's HTML (or its plain text)."""
    out: dict[str, Any] = {}
    for block in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in _walk(data):
            a = node.get("address")
            if "address" not in out and isinstance(a, dict) and a.get("streetAddress"):
                tail = " ".join(str(x) for x in (a.get("addressRegion"), a.get("postalCode")) if x)
                out["address"] = ", ".join(str(x) for x in (a["streetAddress"], a.get("addressLocality"), tail) if x)
            for key, name in (("numberOfBedrooms", "bedrooms"), ("numberOfBathroomsTotal", "bathrooms"), ("numberOfBathrooms", "bathrooms")):
                if name not in out and _number(node.get(key)) is not None:
                    out[name] = _number(node[key])
            offer = node.get("offers")
            price = _number(offer.get("price")) if isinstance(offer, dict) else _number(node.get("price"))
            if "asking_rent" not in out and price and 300 <= price <= 30000:
                out["asking_rent"] = price

    head = " ".join(re.findall(r"<title[^>]*>(.*?)</title>", page, re.S | re.I))
    head += " " + " ".join(re.findall(r'<meta[^>]+(?:og:title|og:description|name="description")[^>]+content="([^"]*)"', page, re.I))
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
    body = html_lib.unescape(re.sub(r"<[^>]+>", " ", body))
    head = html_lib.unescape(head)
    for text in (head, body[:20000]):
        if "asking_rent" not in out:
            for m in re.finditer(r"\$\s?(\d{1,2},?\d{3})(?!\d)", text):
                price = _number(m[1])
                if price and 300 <= price <= 30000:
                    out["asking_rent"] = price
                    break
        if "bedrooms" not in out:
            m = re.search(r"(\d)\s*-?\s*(?:bd|bds|bed|beds|bedroom|bedrooms|br)\b", text, re.I)
            if m:
                out["bedrooms"] = float(m[1])
            elif re.search(r"\bstudio\b", text, re.I):
                out["bedrooms"] = 0.0
        if "bathrooms" not in out:
            m = re.search(r"(\d(?:\.5)?)\s*-?\s*(?:ba|bath|baths|bathroom|bathrooms)\b", text, re.I)
            if m:
                out["bathrooms"] = float(m[1])
        if "address" not in out:
            m = re.search(rf"\b(\d{{1,6}} (?:[A-Z0-9][A-Za-z0-9']* ){{1,4}}?{_SUFFIX})\b\.?[^,\n]{{0,24}},\s*San Francisco(?:,?\s*CA)?(?:\s+(9\d{{4}}))?", text, re.I)
            if m:
                out["address"] = f"{m[1]}, San Francisco, CA" + (f" {m[2]}" if m[2] else "")
    return out


def _public_host(host: str | None) -> bool:
    """Only real sites: never this machine or a private network."""
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." in host
    return ip.is_global


def _fetch(url: str) -> str | None:
    import httpx

    try:
        for _ in range(4):  # follow redirects by hand so each hop is checked
            p = urlparse(url)
            if p.scheme not in ("http", "https") or not _public_host(p.hostname):
                return None
            r = httpx.get(url, headers={"user-agent": _UA, "accept-language": "en-US,en"}, timeout=8, follow_redirects=False)
            if r.is_redirect and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            return r.text[:1_500_000] if r.status_code == 200 else None
    except httpx.HTTPError:
        return None
    return None


def _exa(url: str) -> str | None:
    import httpx

    key = os.environ.get("EXA_API_KEY")
    if not key:
        return None
    try:
        r = httpx.post("https://api.exa.ai/contents", headers={"x-api-key": key}, json={"urls": [url], "text": True}, timeout=15)
        hit = (r.json().get("results") or [None])[0] if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    return f"<title>{hit.get('title') or ''}</title>\n{hit.get('text') or ''}" if hit else None


def from_url(url: str) -> dict[str, Any]:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not _public_host(p.hostname):
        return {"found": False, "error": "That is not a link to a listing."}
    out: dict[str, Any] = {}
    read_from: list[str] = []
    page = _fetch(url)
    if page:
        out = parse(page)
        if out:
            read_from.append("page")
    if "asking_rent" not in out:  # blocked, or a page that hides its details from a plain fetch
        text = _exa(url)
        extra = {k: v for k, v in parse(text).items() if k not in out} if text else {}
        if extra:
            out.update(extra)
            read_from.append("exa")
    slug = from_slug(url)
    if slug and "address" not in out:
        out["address"] = slug
        read_from.append("link")
    return {"found": bool(out), **out, "missing": [f for f in FIELDS if f not in out], "read_from": read_from}
