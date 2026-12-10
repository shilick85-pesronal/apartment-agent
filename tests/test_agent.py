"""Offline tests: Yad2 responses are simulated with the real page structure."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import filters, main, notify  # noqa: E402
from agent.yad2 import Yad2Client  # noqa: E402

CFG = {
    "search": {"city_id": 5000, "min_rooms": 4, "max_price": 12000, "max_pages": 2},
    "neighborhoods": ["הצפון הישן", "בבלי", "תכנית ל", "צהלה"],
    "requirements": {"elevator_if_not_ground": True, "mamad": True, "pets_allowed": True},
    "preferences": {"parquet": True, "balcony": True},
    "notify": {"max_telegram_per_run": 10, "photos_per_listing": 3,
               "message_template": "היי, לגבי הדירה ב{address}"},
}


def feed_item(token, nbh, price=11000, rooms=4, floor=3):
    return {"token": token, "price": price,
            "address": {"city": {"text": "תל אביב יפו"}, "neighborhood": {"text": nbh},
                        "street": {"text": "ארלוזורוב"}, "house": {"floor": floor, "number": 10}},
            "additionalDetails": {"property": {"text": "דירה"}, "roomsCount": rooms, "squareMeter": 100},
            "metaData": {"coverImage": f"https://img.yad2.co.il/{token}.jpg",
                         "images": [f"https://img.yad2.co.il/{token}_{i}.jpg" for i in range(4)]},
            "customer": {}}


def item(token, floor=3, elevator=True, mamad=True, desc="דירה יפה עם פרקט. טלפון 052-1234567"):
    return {"token": token, "price": 11000,
            "additionalDetails": {"roomsCount": 4, "squareMeter": 100, "balconiesCount": 1,
                                  "entranceDate": "2027-01-01T00:00:00", "isEnterDateFlexible": True},
            "inProperty": {"includeElevator": elevator, "includeSecurityRoom": mamad,
                           "includeBalcony": True},
            "address": {"street": {"text": "ארלוזורוב"}, "house": {"floor": floor, "number": 10}},
            "metaData": {"description": desc, "images": [f"https://img.yad2.co.il/{token}_{i}.jpg" for i in range(5)]},
            "customer": {"name": "דני"}}


def page(name, data):
    nd = {"props": {"pageProps": {"dehydratedState": {"queries": [
        {"queryKey": ["other"], "state": {"data": {}}},
        {"queryKey": [name, {}], "state": {"data": data}}]}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(nd)}</script></html>'


class FakeResp:
    def __init__(self, text): self.text, self.status_code = text, 200
    def raise_for_status(self): pass


class FakeSession:
    def __init__(self, routes): self.routes, self.headers, self.calls = routes, {}, []
    def get(self, url, timeout=None):
        self.calls.append(url)
        for k, v in self.routes.items():
            if k in url:
                return FakeResp(v)
        raise AssertionError("unexpected url " + url)


ITEMS = {
    "good1": item("good1"),                                   # match, parquet + balcony
    "noelev": item("noelev", floor=2, elevator=False),        # floor 2 without elevator → reject
    "ground": item("ground", floor=0, elevator=False),        # ground floor, no elevator → OK
    "nomamad": item("nomamad", mamad=False, desc="דירה מקסימה"),      # reject
    "mamadtxt": item("mamadtxt", mamad=False, desc='יש ממ"ד גדול'),   # flag missing but text says → OK
    "nopets": item("nopets", desc="דירה מעולה, ללא בעלי חיים"),         # reject
}


def build_session():
    feed = {"private": [feed_item(t, "הצפון הישן - צפון") for t in ITEMS]
            + [feed_item("far", "יפו ד"),                        # wrong neighborhood
               feed_item("pricey", "בבלי", price=15000)],         # too expensive
            "agency": [feed_item("good1", "הצפון הישן - צפון")],   # duplicate across buckets
            "pagination": {"total": 8, "totalPages": 1}}
    routes = {"/realestate/rent?": page("realestate-rent-feed", feed)}
    for t, d in ITEMS.items():
        routes[f"/realestate/item/{t}"] = page("item", d)
    return FakeSession(routes)


def test_pipeline(tmp_path, monkeypatch):
    sess = build_session()
    client = Yad2Client(session=sess, delay=(0, 0))
    feed = client.search(5000, 4, 12000, 2)
    assert len({l.id for l in feed}) == len(feed) == 8
    cands = [l for l in feed if filters.basic_ok(l, CFG)]
    assert {l.id for l in cands} == set(ITEMS)
    results = {}
    for l in cands:
        client.enrich(l)
        results[l.id] = filters.full_ok(l, CFG)[0]
    assert results == {"good1": True, "noelev": False, "ground": True,
                       "nomamad": False, "mamadtxt": True, "nopets": False}
    good = [l for l in cands if l.id == "good1"][0]
    filters.score(good, CFG)
    assert "⭐ פרקט" in good.extras and "⭐ מרפסת" in good.extras
    assert good.phone == "0521234567"
    link = notify.wa_contact_link(good, CFG["notify"]["message_template"])
    assert link.startswith("https://wa.me/972521234567?text=")
    assert len(good.images) == 5 and good.entrance_date == "2027-01-01 (גמיש)"
    html = notify._listing_html(good, CFG["notify"]["message_template"])
    assert "wa.me" in html and good.url in html


def test_run_dedupes_and_notifies(tmp_path, monkeypatch):
    sess = build_session()
    monkeypatch.setattr(main, "Yad2Client", lambda: Yad2Client(session=sess, delay=(0, 0)))
    monkeypatch.setattr(main, "STATE", tmp_path / "seen.json")
    monkeypatch.setattr(main.yaml, "safe_load", lambda _: CFG)
    sent_email, sent_wa = [], []
    monkeypatch.setattr(main, "send_email", lambda ls, tpl: sent_email.append(ls))

    class WA:
        enabled = True
        chat_id = "123"
        def __init__(self, chat_id=None): pass
        def send_listing(self, l, tpl, n): sent_wa.append(l.id)
        def send_text(self, t): sent_wa.append("text")
    monkeypatch.setattr(main, "Telegram", WA)
    monkeypatch.setattr(main.time, "sleep", lambda s: None)

    m1 = main.run()
    assert {l.id for l in m1} == {"good1", "ground", "mamadtxt"}
    assert m1[0].id == "good1"                      # preferences rank first
    assert len(sent_email) == 1 and len(sent_wa) == 3
    m2 = main.run()                                 # second run: nothing new
    assert m2 == [] and len(sent_email) == 1
    st = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    assert len(st["seen"]) == 6


def test_pets_regex():
    for t in ["ללא בעלי חיים", "בלי חיות", "אין כלבים", "לא מתאים לבעלי חיים", "ללא חיות מחמד"]:
        assert filters.NO_PETS_RE.search(t), t
    for t in ["בעלי חיים בהסכמה", "מתאים לבעלי חיים", "אפשר עם כלב"]:
        assert not filters.NO_PETS_RE.search(t), t


def test_telegram(monkeypatch):
    calls = []

    class R:
        def __init__(self, res): self.res = res
        def json(self): return {"ok": True, "result": self.res}

    def fake_post(url, json=None, timeout=None):
        method = url.rsplit("/", 1)[-1]
        calls.append((method, json))
        if method == "getUpdates":
            return R([{"message": {"chat": {"id": 42}}}])
        return R({})
    monkeypatch.setattr(notify.requests, "post", fake_post)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    tg = notify.Telegram()
    assert tg.enabled and tg.chat_id == "42"
    sess = build_session()
    l = Yad2Client(session=sess, delay=(0, 0)).search(5000, 4, 12000, 1)[0]
    Yad2Client(session=sess, delay=(0, 0)).enrich(l)
    filters.score(l, CFG)
    tg.send_listing(l, CFG["notify"]["message_template"], 3)
    methods = [c[0] for c in calls]
    assert methods == ["getUpdates", "sendMediaGroup", "sendMessage"]
    assert len(calls[1][1]["media"]) == 3
    kb = calls[2][1]["reply_markup"]["inline_keyboard"]
    assert kb[0][0]["url"] == l.url and kb[1][0]["url"].startswith("https://wa.me/972")
