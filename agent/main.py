"""Apartment agent: find new rentals that match config.yaml and notify."""
import argparse
import json
import logging
import os
import time
from pathlib import Path

import yaml

from . import filters
from .notify import Telegram, send_email, summary_lines
from .yad2 import BlockedError, Yad2Client

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "seen.json"
log = logging.getLogger("agent")


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"seen": {}, "blocked_streak": 0}


def save_state(st):
    STATE.parent.mkdir(exist_ok=True)
    # keep the file small: forget listings not seen for 60 days
    cutoff = time.time() - 60 * 86400
    st["seen"] = {k: v for k, v in st["seen"].items() if v.get("t", 0) > cutoff}
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def run(dry_run=False):
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    st = load_state()
    seen = st["seen"]
    yad2 = Yad2Client()
    s = cfg["search"]

    try:
        feed = yad2.search(s["city_id"], s["min_rooms"], s["max_price"], s.get("max_pages", 5))
        st["blocked_streak"] = 0
    except BlockedError as e:
        st["blocked_streak"] = st.get("blocked_streak", 0) + 1
        log.error("Yad2 blocked this run: %s (streak %s)", e, st["blocked_streak"])
        save_state(st)
        if st["blocked_streak"] in (6, 48):   # ~3h and ~1 day of failures → tell the user once
            tg = Telegram(st.get("telegram_chat_id"))
            if tg.enabled and not dry_run:
                tg.send_text("⚠️ סוכן הדירות: יד2 חוסם את הסריקה כבר זמן מה. כדאי לבדוק את הלוגים ב-GitHub.")
        return []

    candidates = [l for l in feed if l.key not in seen and filters.basic_ok(l, cfg)]
    log.info("feed=%s, new candidates=%s", len(feed), len(candidates))

    matches = []
    now = time.time()
    for l in candidates:
        try:
            yad2.enrich(l)
        except Exception as e:      # don't mark as seen — retry next run
            log.warning("could not open %s: %s", l.url, e)
            continue
        ok, why = filters.full_ok(l, cfg)
        seen[l.key] = {"t": now, "ok": ok, "price": l.price}
        if not ok:
            log.info("skip %s (%s) — %s", l.id, l.neighborhood, why)
            continue
        filters.score(l, cfg)
        matches.append(l)

    matches.sort(key=lambda x: (-x.score, x.price or 0))
    log.info("matches: %s", len(matches))

    if matches and not dry_run:
        n = cfg["notify"]
        tpl = n.get("message_template", "")
        try:
            send_email(matches, tpl)
        except Exception as e:
            log.error("email failed: %s", e)
        tg = Telegram(st.get("telegram_chat_id"))
        if tg.enabled:
            st["telegram_chat_id"] = tg.chat_id
            limit = n.get("max_telegram_per_run", 10)
            for l in matches[:limit]:
                try:
                    tg.send_listing(l, tpl, n.get("photos_per_listing", 3))
                    time.sleep(1.5)
                except Exception as e:
                    log.error("telegram failed for %s: %s", l.id, e)
            if len(matches) > limit:
                tg.send_text(f"➕ ועוד {len(matches) - limit} דירות מתאימות — כל הפרטים במייל.")
    elif dry_run:
        for l in matches:
            print("\n".join(["-" * 40, *summary_lines(l), l.url]))

    if not dry_run:
        save_state(st)
    return matches


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="print matches, send nothing, keep state")
    p.add_argument("--test-notify", action="store_true", help="send one sample message to email + Telegram")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.test_notify:
        from .models import Listing
        demo = Listing(source="yad2", id="demo", url="https://www.yad2.co.il/realestate/rent",
                       price=11500, rooms=4, floor=3, sqm=105, city="תל אביב יפו",
                       neighborhood="הצפון הישן", street="דיזנגוף", property_type="דירה",
                       elevator=True, mamad=True, balcony=True, extras=["⭐ מרפסת"],
                       phone="0500000000", images=[])
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        tpl = cfg["notify"]["message_template"]
        print("email:", send_email([demo], tpl))
        st = load_state()
        tg = Telegram(st.get("telegram_chat_id"))
        print("telegram enabled:", tg.enabled)
        if tg.enabled:
            demo.images = ["https://img.yad2.co.il/Pic/202612/06/2_6/o/o2_6_1_07003_20261206091743.jpg"]
            tg.send_listing(demo, tpl, 1)
            st["telegram_chat_id"] = tg.chat_id
            save_state(st)
        return
    run(dry_run=a.dry_run)


if __name__ == "__main__":
    main()
