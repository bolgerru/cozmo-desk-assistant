"""Alerts on the owner's phone (owner asked): he needs a hand, or a deadline is near. Part of jarvis_app.py, not a script.

They go through the phone maker's push service, as every app's do, locked on this PC with a key only that phone has (RFC 8291), so nobody on the way can
read them. The words are built here from his own state and the deadlines' titles and times, never by a Claude. The keys and the phone's address for
alerts are in alerts.json, which stays on this PC.
"""

import base64
import http.client
import json
import os
import re
import ssl
import struct
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import certifi
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

FILE = Path(__file__).resolve().parent / "alerts.json"
# Only the real push services: the phone's browser names the address, and this PC must not be sent anywhere else by it
SERVICES = re.compile(r"(web\.push\.apple\.com|fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com|[a-z0-9-]+\.notify\.windows\.com)")
CONTACT = "https://example.com"  # the services want an address for whoever runs this. It names nobody on purpose
MOST_PHONES = 5
SETTLE_S, OLD_S = 60, 3600  # trouble that lasts this long is worth telling; older than that, it's no news
WARN_H = (3, 24)  # hours before a deadline
LOOK_S = 4 * 3600  # how often the calendar and Blackboard are looked up for this, by day


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def un64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def point(key) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def lock_up(words: bytes, phone: bytes, secret: bytes, own=None, salt: bytes | None = None) -> bytes:
    """Encrypted for that phone alone (RFC 8291, aes128gcm). own and salt are given only to check it against the standard's example."""
    own, salt = own or ec.generate_private_key(ec.SECP256R1()), salt or os.urandom(16)
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone))
    make = lambda size, salted, info, start: HKDF(hashes.SHA256(), size, salted, info).derive(start)
    start = make(32, secret, b"WebPush: info\0" + phone + point(own.public_key()), shared)
    key, nonce = make(16, salt, b"Content-Encoding: aes128gcm\0", start), make(12, salt, b"Content-Encoding: nonce\0", start)
    return salt + struct.pack(">IB", 4096, 65) + point(own.public_key()) + AESGCM(key).encrypt(nonce, words + b"\x02", None)


def when(text: str, whole_hour: int = 23) -> datetime:
    """A deadline's time on this PC's clock. One with only a date counts as the end of that day, or whole_hour."""
    if len(text) == 10:
        return datetime.fromisoformat(text).replace(hour=whole_hour, minute=59 if whole_hour == 23 else 0)
    at = datetime.fromisoformat(text)
    return at.astimezone().replace(tzinfo=None) if at.tzinfo else at


def day_words(at: datetime, now: datetime, timed: bool) -> str:
    days = (at.date() - now.date()).days
    return ("today" if days == 0 else "tomorrow" if days == 1 else f"on {at:%A}") + (f" at {at:%H:%M}" if timed else "")


def trouble(state: dict, seen: float, at: float) -> tuple[str, str, str] | None:
    """(key, title, words) if he needs a hand. state: alive_state.json. seen: when he last wrote down his battery."""
    try:
        since = time.mktime(time.strptime(state["since"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, TypeError, ValueError):
        return None
    how, why = state.get("state"), re.sub(r" \(.*$", "", str(state.get("why") or ""))
    if how == "out":  # he writes his battery down every 10 s while he is out, so his program has stopped
        lost = max(since, seen)
        return ("gone " + state["since"], "Jarvis has stopped", "He was out on the desk and his program isn't running.") if SETTLE_S * 2 < at - lost < OLD_S else None
    if how not in ("stuck", "no contact") or not SETTLE_S < at - since < OLD_S or "picked up" in why:  # picked up: somebody is there
        return None
    why = (why[:1].upper() + why[1:] + "." if why else "")
    return f"{how} {state['since']}", "Jarvis needs a hand" if how == "stuck" else "Lost touch with Jarvis", why or "He is off his charger."


def near(rows: list[dict], now: datetime, sent) -> tuple[list[str], str, str] | None:
    """(keys, title, words) for the first deadline that has come close and hasn't been said at that distance."""
    for r in rows:
        try:
            at = when(r["due"], r.get("whole_hour", 23))
        except (KeyError, TypeError, ValueError):
            continue
        left = (at - now).total_seconds() / 3600
        close = [h for h in WARN_H if 0 < left <= h]
        keys = [f"{r['title']} {r['due']} {h}" for h in close]
        if r.get("done") or not close or keys[0] in sent:
            continue
        return keys, r["title"], ("It's " if r.get("exam") and len(r["due"]) == 10 else "Starts " if r.get("exam") else "Due ") + day_words(at, now, len(r["due"]) > 10) + "."
    return None


class Alerts:
    def __init__(self, path: Path = FILE):
        self.path, self.lock = path, threading.RLock()
        try:
            self.kept = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.kept = {}
        self.kept = {"key": self.kept.get("key"), "phones": self.kept.get("phones") or [], "sent": self.kept.get("sent") or {}}

    def save(self) -> None:
        new = self.path.with_suffix(".new")
        new.write_text(json.dumps(self.kept), encoding="utf-8")
        new.replace(self.path)

    def key(self):
        with self.lock:
            if not self.kept["key"]:
                self.kept["key"] = b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))
                self.save()
            return ec.derive_private_key(int.from_bytes(un64(self.kept["key"]), "big"), ec.SECP256R1())

    def public(self) -> str:
        return b64(point(self.key().public_key()))

    def add(self, phone: dict) -> None:
        """Raises ValueError for anything that isn't a phone at a real push service."""
        url, p256dh, auth = str(phone["endpoint"]), str(phone["keys"]["p256dh"]), str(phone["keys"]["auth"])
        at = urlparse(url)
        if at.scheme != "https" or at.port not in (None, 443) or at.username or not SERVICES.fullmatch(at.hostname or "") or len(url) > 1000 or re.search(r"\s", url):
            raise ValueError("not a push service")
        if len(un64(auth)) != 16:
            raise ValueError("odd key")
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), un64(p256dh))
        with self.lock:
            new = {"endpoint": url, "p256dh": p256dh, "auth": auth}
            if new not in self.kept["phones"]:
                self.kept["phones"] = [p for p in self.kept["phones"] if p["endpoint"] != url][-MOST_PHONES + 1:] + [new]
                self.save()

    def drop(self, endpoint: str) -> None:
        with self.lock:
            self.kept["phones"] = [p for p in self.kept["phones"] if p["endpoint"] != endpoint]
            self.save()

    def pass_for(self, host: str) -> str:
        """Shows the service that this is the same sender the phone said yes to (RFC 8292)."""
        part = lambda d: b64(json.dumps(d, separators=(",", ":")).encode())
        body = part({"typ": "JWT", "alg": "ES256"}) + "." + part({"aud": f"https://{host}", "exp": int(time.time()) + 12 * 3600, "sub": CONTACT})
        r, s = decode_dss_signature(self.key().sign(body.encode(), ec.ECDSA(hashes.SHA256())))
        return f"vapid t={body}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={self.public()}"

    def post(self, phone: dict, body: bytes) -> int:
        at = urlparse(phone["endpoint"])
        # certifi's list, as Windows' own didn't have what signs Apple's certificate, and no alert got out. Never turn the check off
        line = http.client.HTTPSConnection(at.hostname, 443, timeout=15, context=ssl.create_default_context(cafile=certifi.where()))
        try:
            line.request("POST", at.path + (f"?{at.query}" if at.query else ""), body, {
                "Authorization": self.pass_for(at.hostname), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": "3600", "Urgency": "high"})
            return line.getresponse().status
        finally:
            line.close()

    def send(self, title: str, words: str, page: str = "robot") -> int:
        """To every phone that asked. How many took it."""
        body, took = json.dumps({"title": title[:120], "words": words[:300], "page": page}).encode(), 0
        for phone in list(self.kept["phones"]):
            try:
                code = self.post(phone, lock_up(body, un64(phone["p256dh"]), un64(phone["auth"])))
            except (OSError, http.client.HTTPException) as e:
                print(f"An alert didn't get out: {type(e).__name__}", flush=True)
                continue
            if code in (404, 410):  # that phone has turned them off, or taken the app away
                self.drop(phone["endpoint"])
            elif code >= 300:
                print(f"An alert was refused: {code}", flush=True)
            took += 200 <= code < 300
        return took

    def tell(self, keys: list[str], title: str, words: str, page: str) -> None:
        """Say something once. If no phone took it, it is tried again the next time round."""
        if self.send(title, words, page):
            with self.lock:
                at = time.time()
                self.kept["sent"] = {k: t for k, t in self.kept["sent"].items() if at - t < 90 * 86400} | {k: at for k in keys}
                self.save()

    def step(self, state: dict, seen: float, night: bool, rows: list[dict], now: datetime | None = None) -> None:
        """One look at whether there is something to tell. night: told good night, so nothing until the morning."""
        now = now or datetime.now()
        if night or not self.kept["phones"]:
            return
        bad = trouble(state, seen, now.timestamp())
        if bad and bad[0] not in self.kept["sent"]:
            self.tell([bad[0]], bad[1], bad[2], "robot")
        if not 1 <= now.hour < 8:
            soon = near(rows, now, self.kept["sent"])
            if soon:
                self.tell(*soon, "today")
