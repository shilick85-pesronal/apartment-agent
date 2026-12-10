import html
import logging
import os
import smtplib
import urllib.parse
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests

from .models import Listing

log = logging.getLogger(__name__)


def _env(name, default=""):
    return (os.environ.get(name) or default).strip()


def wa_contact_link(l: Listing, template: str) -> str:
    """wa.me link that opens a chat with the advertiser with a ready message."""
    if not l.phone:
        return ""
    intl = "972" + l.phone.lstrip("0")
    msg = template.format(address=l.address or l.neighborhood)
    return f"https://wa.me/{intl}?text={urllib.parse.quote(msg)}"


def _fmt_price(p):
    return f"{p:,} ₪" if p else "מחיר לא צוין"


def _floor_text(f):
    if f is None:
        return "קומה לא צוינה"
    return "קומת קרקע" if f == 0 else f"קומה {f}"


def summary_lines(l: Listing) -> list:
    lines = [
        f"🏠 {l.property_type or 'דירה'} · {l.rooms} חד׳ · {_fmt_price(l.price)}",
        f"📍 {l.address}",
        f"🏢 {_floor_text(l.floor)} · מעלית: {'✅' if l.elevator else '❌'} · ממ״ד: {'✅' if l.mamad else 'לפי התיאור'}"
        + (f" · {l.sqm} מ״ר" if l.sqm else ""),
    ]
    if l.entrance_date:
        lines.append(f"📅 כניסה: {l.entrance_date}")
    if l.extras:
        lines.append(" · ".join(l.extras))
    lines.append(f"👤 {'תיווך: ' + l.contact_name if l.is_agency else 'פרטי'}"
                 + (f" · {l.phone}" if l.phone else ""))
    return lines


# ---------------- Telegram bot ----------------
class Telegram:
    """Sends listings through a Telegram bot (official Bot API, free).

    Needs TELEGRAM_BOT_TOKEN. TELEGRAM_CHAT_ID is optional: if it is missing, the
    chat is found automatically from the last message someone sent the bot.
    """

    def __init__(self, chat_id=""):
        self.token = _env("TELEGRAM_BOT_TOKEN")
        self.chat_id = _env("TELEGRAM_CHAT_ID") or str(chat_id or "")
        if self.token and not self.chat_id:
            self.chat_id = self.discover_chat_id()

    @property
    def enabled(self):
        return bool(self.token and self.chat_id)

    def _call(self, method, payload):
        r = requests.post(f"https://api.telegram.org/bot{self.token}/{method}",
                          json=payload, timeout=60)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"telegram {method}: {data.get('description')}")
        return data["result"]

    def discover_chat_id(self) -> str:
        try:
            updates = self._call("getUpdates", {"limit": 100})
        except Exception as e:
            log.error("telegram: %s", e)
            return ""
        for u in reversed(updates):
            chat = (u.get("message") or {}).get("chat") or {}
            if chat.get("id"):
                log.info("telegram: found chat id %s", chat["id"])
                return str(chat["id"])
        log.warning("telegram: no chat found — send any message to your bot first")
        return ""

    def send_text(self, text, buttons=None):
        payload = {"chat_id": self.chat_id, "text": text, "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [[b] for b in buttons]}
        return self._call("sendMessage", payload)

    def send_listing(self, l: Listing, template: str, n_photos: int):
        text = "\n".join(summary_lines(l))
        buttons = [{"text": "🔗 פתיחת המודעה", "url": l.url}]
        link = wa_contact_link(l, template)
        if link:
            buttons.append({"text": "💬 וואטסאפ למפרסם", "url": link})
        photos = l.images[:max(0, min(n_photos, 10))]
        if len(photos) >= 2:
            try:
                self._call("sendMediaGroup", {"chat_id": self.chat_id, "media": [
                    {"type": "photo", "media": u} for u in photos]})
            except Exception as e:
                log.warning("telegram photos failed for %s: %s", l.id, e)
        elif photos:
            try:
                self._call("sendPhoto", {"chat_id": self.chat_id, "photo": photos[0]})
            except Exception as e:
                log.warning("telegram photo failed for %s: %s", l.id, e)
        self.send_text(text, buttons)


# ---------------- Email (SMTP, e.g. Gmail app password) ----------------
def _listing_html(l: Listing, template: str) -> str:
    e = html.escape
    imgs = "".join(
        f'<img src="{e(u)}" style="width:32%;max-width:190px;height:130px;object-fit:cover;'
        f'border-radius:6px;margin:2px" alt="">' for u in l.images[:3])
    link = wa_contact_link(l, template)
    buttons = (f'<a href="{e(l.url)}" style="background:#ff7100;color:#fff;padding:8px 14px;'
               f'border-radius:6px;text-decoration:none;margin-left:6px">לפתיחת המודעה ושליחת הודעה</a>')
    if link:
        buttons += (f'<a href="{e(link)}" style="background:#25d366;color:#fff;padding:8px 14px;'
                    f'border-radius:6px;text-decoration:none">💬 וואטסאפ למפרסם</a>')
    body = "<br>".join(e(x) for x in summary_lines(l))
    desc = e((l.description or "")[:400])
    return (f'<div style="border:1px solid #ddd;border-radius:10px;padding:14px;margin:14px 0">'
            f'<div>{imgs}</div><div style="font-size:15px;line-height:1.7;margin:8px 0">{body}</div>'
            f'<div style="color:#555;font-size:13px;margin-bottom:10px">{desc}</div>{buttons}</div>')


def send_email(listings: list, template: str):
    host = _env("SMTP_HOST", "smtp.gmail.com")
    port = int(_env("SMTP_PORT", "465"))
    user, pwd = _env("SMTP_USER"), _env("SMTP_PASSWORD")
    to = _env("EMAIL_TO") or user
    if not (user and pwd and to):
        log.warning("email not configured — skipping")
        return False
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"🏠 {len(listings)} דירות חדשות שמתאימות לך"
    msg["From"], msg["To"] = user, to
    plain = "\n\n".join("\n".join(summary_lines(l)) + f"\n{l.url}" for l in listings)
    rich = ('<div dir="rtl" style="font-family:Arial,sans-serif;max-width:640px">'
            f'<h2>נמצאו {len(listings)} דירות חדשות</h2>'
            + "".join(_listing_html(l, template) for l in listings) + "</div>")
    msg.attach(MIMEText(plain, "plain", "utf-8"))
    msg.attach(MIMEText(rich, "html", "utf-8"))
    with smtplib.SMTP_SSL(host, port, timeout=60) as s:
        s.login(user, pwd)
        s.sendmail(user, [a.strip() for a in to.split(",")], msg.as_string())
    return True
