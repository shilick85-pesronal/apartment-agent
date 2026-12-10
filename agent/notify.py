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


# ---------------- WhatsApp (Green API) ----------------
class GreenAPI:
    def __init__(self):
        self.instance = _env("GREEN_API_INSTANCE_ID")
        self.token = _env("GREEN_API_TOKEN")
        self.base = _env("GREEN_API_URL", "https://api.green-api.com").rstrip("/")
        self.chat_id = _env("WHATSAPP_TO")          # e.g. 972501234567
        if self.chat_id and "@" not in self.chat_id:
            self.chat_id = self.chat_id.lstrip("+") + "@c.us"

    @property
    def enabled(self):
        return bool(self.instance and self.token and self.chat_id)

    def _call(self, method, payload):
        url = f"{self.base}/waInstance{self.instance}/{method}/{self.token}"
        r = requests.post(url, json=payload, timeout=60)
        r.raise_for_status()
        return r.json()

    def send_text(self, text):
        return self._call("sendMessage", {"chatId": self.chat_id, "message": text})

    def send_image(self, url, caption=""):
        name = url.rsplit("/", 1)[-1].split("?")[0] or "photo.jpg"
        return self._call("sendFileByUrl", {"chatId": self.chat_id, "urlFile": url,
                                            "fileName": name, "caption": caption})

    def send_listing(self, l: Listing, template: str, n_photos: int):
        text = "\n".join(summary_lines(l))
        text += f"\n\n🔗 למודעה: {l.url}"
        link = wa_contact_link(l, template)
        if link:
            text += f"\n💬 לשליחת הודעה למפרסם: {link}"
        photos = l.images[:n_photos]
        if photos:
            self.send_image(photos[0], caption=text)
            for p in photos[1:]:
                self.send_image(p)
        else:
            self.send_text(text)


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
