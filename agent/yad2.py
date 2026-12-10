"""Yad2 source.

Yad2 is a Next.js site: every search page and listing page embeds its data as
JSON in <script id="__NEXT_DATA__">. We read that JSON rather than the HTML.
"""
import json
import logging
import random
import re
import time

import requests

from .models import Listing

log = logging.getLogger(__name__)

BASE = "https://www.yad2.co.il"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
}
NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
FEED_BUCKETS = ("private", "agency", "yad2", "platinum", "kingOfTheHar", "trio",
                "booster", "leadingBroker")


class BlockedError(Exception):
    """Yad2 answered with a captcha / bot-protection page."""


class Yad2Client:
    def __init__(self, session=None, delay=(2.0, 4.5)):
        self.s = session or requests.Session()
        self.s.headers.update(HEADERS)
        self.delay = delay

    def _get_next_data(self, url: str) -> dict:
        time.sleep(random.uniform(*self.delay))
        r = self.s.get(url, timeout=30)
        r.raise_for_status()
        m = NEXT_DATA_RE.search(r.text)
        if not m:
            if "captcha" in r.text.lower() or "shieldsquare" in r.text.lower():
                raise BlockedError(f"captcha page at {url}")
            raise BlockedError(f"no __NEXT_DATA__ at {url} (status {r.status_code})")
        return json.loads(m.group(1))

    # ---------- search feed ----------
    def search(self, city_id: int, min_rooms, max_price, max_pages: int) -> list:
        out, seen = [], set()
        for page in range(1, max_pages + 1):
            url = (f"{BASE}/realestate/rent?city={city_id}&minRooms={min_rooms}"
                   f"&maxPrice={max_price}&page={page}")
            data = self._get_next_data(url)
            feed = find_query(data, "realestate-rent-feed")
            if not feed:
                log.warning("yad2: no feed on page %s", page)
                break
            items = parse_feed(feed)
            new = 0
            for i in items:
                if i.id not in seen:
                    seen.add(i.id)
                    out.append(i)
                    new += 1
            total_pages = (feed.get("pagination") or {}).get("totalPages") or 1
            log.info("yad2 page %s/%s: %s listings", page, total_pages, new)
            if page >= total_pages:
                break
        return out

    # ---------- listing page ----------
    def enrich(self, listing: Listing) -> Listing:
        data = self._get_next_data(f"{BASE}/realestate/item/{listing.id}")
        item = find_query(data, "item")
        if item:
            apply_item(listing, item)
        return listing


def find_query(next_data: dict, name: str):
    try:
        queries = next_data["props"]["pageProps"]["dehydratedState"]["queries"]
    except (KeyError, TypeError):
        return None
    for q in queries:
        if q.get("queryKey", [None])[0] == name:
            return (q.get("state") or {}).get("data")
    return None


def _as_int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def parse_feed(feed: dict) -> list:
    out = []
    for bucket in FEED_BUCKETS:
        for raw in feed.get(bucket) or []:
            if not isinstance(raw, dict) or not raw.get("token"):
                continue
            out.append(parse_feed_item(raw))
    return out


def parse_feed_item(raw: dict) -> Listing:
    addr = raw.get("address") or {}
    det = raw.get("additionalDetails") or {}
    meta = raw.get("metaData") or {}
    token = raw["token"]
    images = meta.get("images") or ([meta["coverImage"]] if meta.get("coverImage") else [])
    return Listing(
        source="yad2",
        id=token,
        url=f"{BASE}/realestate/item/{token}",
        price=_as_int(raw.get("price")),
        rooms=det.get("roomsCount"),
        floor=_as_int((addr.get("house") or {}).get("floor")),
        sqm=_as_int(det.get("squareMeter")),
        city=(addr.get("city") or {}).get("text", ""),
        neighborhood=(addr.get("neighborhood") or {}).get("text", ""),
        street=_street(addr),
        property_type=(det.get("property") or {}).get("text", ""),
        images=images,
        is_agency=bool((raw.get("customer") or {}).get("agencyName")),
        contact_name=(raw.get("customer") or {}).get("agencyName", ""),
    )


def _street(addr: dict) -> str:
    st = (addr.get("street") or {}).get("text", "")
    num = (addr.get("house") or {}).get("number")
    return f"{st} {num}".strip() if st and num else st


def apply_item(l: Listing, item: dict) -> None:
    det = item.get("additionalDetails") or {}
    inp = item.get("inProperty") or {}
    meta = item.get("metaData") or {}
    addr = item.get("address") or {}
    cust = item.get("customer") or {}
    l.description = meta.get("description") or ""
    l.elevator = inp.get("includeElevator")
    l.mamad = inp.get("includeSecurityRoom")
    l.balcony = bool(inp.get("includeBalcony") or det.get("balconiesCount"))
    l.parking = bool(inp.get("includeParking") or det.get("parkingSpacesCount"))
    if meta.get("images"):
        l.images = meta["images"]
    if det.get("entranceDate"):
        l.entrance_date = det["entranceDate"][:10]
    if det.get("isEnterDateFlexible"):
        l.entrance_date = (l.entrance_date + " (גמיש)").strip()
    if (addr.get("house") or {}).get("floor") is not None:
        l.floor = _as_int(addr["house"]["floor"])
    l.street = _street(addr) or l.street
    l.sqm = _as_int(det.get("squareMeter")) or l.sqm
    l.is_agency = bool(cust.get("agencyName"))
    l.contact_name = cust.get("agencyName") or cust.get("name") or l.contact_name
