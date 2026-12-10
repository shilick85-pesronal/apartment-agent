import re

from .models import Listing

NO_PETS_RE = re.compile(
    r"(ללא|בלי|אין|לא\s+(?:מתאים|מתאימה|מאושר|מאושרים|מאפשר|מאפשרים))\s*(?:ל|ב)?(?:בעלי\s*חיים|חיות(?:\s*מחמד)?|כלבים|חתולים)")
MAMAD_RE = re.compile(r'ממ["״\']?ד|מרחב\s*מוגן')
PARQUET_RE = re.compile(r"פרקט")
PHONE_RE = re.compile(r"(?<!\d)(0?5\d)[\s\-]?(\d{3})[\s\-]?(\d{4})(?!\d)")


def neighborhood_ok(l: Listing, wanted: list) -> bool:
    if not wanted:
        return True
    return any(w in l.neighborhood for w in wanted)


def basic_ok(l: Listing, cfg: dict) -> bool:
    """Checks possible from the search feed alone (before opening the listing)."""
    s = cfg["search"]
    if l.price and l.price > s["max_price"]:
        return False
    if l.rooms is not None and float(l.rooms) < float(s["min_rooms"]):
        return False
    return neighborhood_ok(l, cfg.get("neighborhoods") or [])


def full_ok(l: Listing, cfg: dict):
    """Checks after the listing page was read. Returns (ok, reason)."""
    req = cfg.get("requirements") or {}
    text = l.description or ""
    if req.get("elevator_if_not_ground", True):
        not_ground = l.floor is not None and l.floor > 0
        if not_ground and not l.elevator:
            return False, f"קומה {l.floor} בלי מעלית"
    if req.get("mamad", True):
        if not (l.mamad or MAMAD_RE.search(text)):
            return False, 'אין ממ"ד'
    if req.get("pets_allowed", True) and NO_PETS_RE.search(text):
        return False, "ללא בעלי חיים"
    return True, ""


def score(l: Listing, cfg: dict) -> None:
    prefs = cfg.get("preferences") or {}
    l.extras, l.score = [], 0
    if prefs.get("parquet") and PARQUET_RE.search(l.description or ""):
        l.extras.append("⭐ פרקט"); l.score += 1
    if prefs.get("balcony") and l.balcony:
        l.extras.append("⭐ מרפסת"); l.score += 1
    if l.parking:
        l.extras.append("חניה")
    if not l.phone:
        m = PHONE_RE.search(l.description or "")
        if m:
            l.phone = "".join(m.groups())
            if not l.phone.startswith("0"):
                l.phone = "0" + l.phone
