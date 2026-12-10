"""NOTIFY CHANNELS — the ways a message can leave the system.

One small interface for every channel, so a new one (SMS, WhatsApp) is a class
here plus one toggle — nothing else changes:

    class Channel:
        name            "web_push" | "email" | "mobile_push" | "sms" | "whatsapp"
        configured()    can it send right now?
        send(target, msg) -> Result(ok, provider_id, error, permanent)

    target  web_push    a push_subscriptions row
            mobile_push a mobile_devices row
            email       {"email": "..."}
            sms         {"phone": "..."}            (not built: no paid provider)
    msg     Message (title, body, url, tag, data, ttl, urgency, html, subject)

`permanent` = the target is gone (unsubscribed browser, uninstalled app, bad
address): the engine disables it and never retries.

Web Push (browsers and the installed dashboard, desktop and phones)
  Standard Web Push with VAPID (RFC 8292) and aes128gcm encryption (RFC 8291),
  written here on `cryptography` + PyJWT — no new dependency. The VAPID key pair
  is created on first use and kept in `notify_keys` (service role only), so
  nothing has to be configured; VAPID_PRIVATE_KEY / VAPID_PUBLIC_KEY override it.

Email: the scheduled-reports sender (report_mailer.send) — it switches on by
  itself once EMAIL_API_KEY and EMAIL_FROM are set on the server.

Mobile push: Firebase Cloud Messaging HTTP v1. Off until FCM_SERVICE_ACCOUNT
  (the service-account JSON, raw or base64) is set; then it just works.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

from database import supabase

log = logging.getLogger("notify_channels")
TIMEOUT_S = 15.0


@dataclass
class Result:
    ok: bool
    provider_id: Optional[str] = None
    error: Optional[str] = None
    permanent: bool = False


@dataclass
class Message:
    title: str
    body: str
    url: Optional[str] = None
    tag: Optional[str] = None
    kind: str = "alert"
    lang: str = "ar"
    ttl: int = 3600
    urgency: str = "high"          # web push: very-low | low | normal | high
    data: dict = field(default_factory=dict)
    subject: Optional[str] = None  # email
    html: Optional[str] = None     # email
    text: Optional[str] = None     # email


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64u(s: str) -> bytes:
    s = (s or "").strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ── server keys (created on first use, kept in notify_keys) ─────────────────
_keys: dict = {}
_keys_lock = threading.Lock()


def _stored_key(name: str, make) -> str:
    if name in _keys:
        return _keys[name]
    with _keys_lock:
        if name in _keys:
            return _keys[name]
        rows = supabase.table("notify_keys").select("value").eq("name", name).limit(1).execute().data or []
        if not rows:
            try:
                supabase.table("notify_keys").insert({"name": name, "value": make()}).execute()
            except Exception:
                pass  # another instance created it first: read theirs
            rows = supabase.table("notify_keys").select("value").eq("name", name).limit(1).execute().data or []
        if not rows:
            raise RuntimeError(f"notify key {name} unavailable")
        _keys[name] = rows[0]["value"]
        return _keys[name]


def receipt_secret() -> bytes:
    env = os.getenv("NOTIFY_RECEIPT_SECRET", "").strip()
    if env:
        return env.encode()
    return _stored_key("receipt_secret", lambda: _b64u(os.urandom(32))).encode()


def receipt_token(delivery_id: str) -> str:
    """Proves a receipt (delivered / opened / acknowledged) is about THIS delivery."""
    return _b64u(hmac.new(receipt_secret(), str(delivery_id).encode(), hashlib.sha256).digest()[:18])


def receipt_ok(delivery_id: str, token: str) -> bool:
    try:
        return hmac.compare_digest(receipt_token(delivery_id), token or "")
    except Exception:
        return False


def _new_vapid() -> str:
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.generate_private_key(ec.SECP256R1())
    return _b64u(k.private_numbers().private_value.to_bytes(32, "big"))


def _vapid_private():
    from cryptography.hazmat.primitives.asymmetric import ec
    raw = os.getenv("VAPID_PRIVATE_KEY", "").strip() or _stored_key("vapid_private", _new_vapid)
    if raw.startswith("-----BEGIN"):
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        return load_pem_private_key(raw.encode(), password=None)
    return ec.derive_private_key(int.from_bytes(_unb64u(raw), "big"), ec.SECP256R1())


def vapid_public_key() -> str:
    """The application server key browsers subscribe with (uncompressed P-256, base64url)."""
    env = os.getenv("VAPID_PUBLIC_KEY", "").strip()
    if env:
        return env
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return _b64u(_vapid_private().public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def _vapid_auth(endpoint: str, subject: str) -> str:
    import jwt
    u = urlparse(endpoint)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": subject}
    token = jwt.encode(claims, _vapid_private(), algorithm="ES256")
    return f"vapid t={token}, k={vapid_public_key()}"


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: Optional[bytes] = None, server_key=None) -> bytes:
    """RFC 8291 aes128gcm: the push service can carry the message but never read it."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    ua_pub_bytes = _unb64u(p256dh)
    auth_secret = _unb64u(auth)
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_bytes)
    as_priv = server_key or ec.generate_private_key(ec.SECP256R1())
    as_pub_bytes = as_priv.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    shared = as_priv.exchange(ec.ECDH(), ua_pub)
    salt = salt or os.urandom(16)

    def hkdf(ikm: bytes, s: bytes, info: bytes, n: int) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=n, salt=s, info=info).derive(ikm)

    ikm = hkdf(shared, auth_secret, b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes, 32)
    cek = hkdf(ikm, salt, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(ikm, salt, b"Content-Encoding: nonce\x00", 12)
    cipher = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack("!IB", 4096, len(as_pub_bytes)) + as_pub_bytes + cipher


# ── channels ────────────────────────────────────────────────────────────────
class Channel:
    name = "base"
    label = ("", "")

    def configured(self) -> bool:
        return False

    def send(self, target: dict, msg: Message) -> Result:  # pragma: no cover - interface
        return Result(False, error="not implemented")


class WebPush(Channel):
    name = "web_push"
    label = ("Browser / installed dashboard", "المتصفح / لوحة التحكم المثبّتة")

    def enabled(self) -> bool:
        return os.getenv("WEB_PUSH", "1").strip().lower() not in ("0", "false", "off", "no")

    def configured(self) -> bool:
        if not self.enabled():
            return False
        try:
            return bool(vapid_public_key())
        except Exception:
            return False

    def send(self, target: dict, msg: Message) -> Result:
        import httpx
        endpoint = target.get("endpoint")
        if not endpoint:
            return Result(False, error="no endpoint", permanent=True)
        body = {"v": 1, "kind": msg.kind, "title": msg.title, "body": msg.body, "url": msg.url, "tag": msg.tag,
                "lang": msg.lang, "urgent": msg.urgency == "high", **(msg.data or {})}
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > 3000:  # keep well under the 4 KB push limit
            body["body"] = body["body"][:300]
            raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        origin = (target.get("origin") or "").strip()
        subject = os.getenv("VAPID_SUBJECT", "").strip() or (origin if origin.startswith("https://") else "mailto:alerts@routemind.app")
        try:
            data = encrypt(raw, target["p256dh"], target["auth"])
            headers = {"Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                       "TTL": str(int(msg.ttl)), "Urgency": msg.urgency, "Authorization": _vapid_auth(endpoint, subject)}
            if msg.tag:  # a newer push about the same thing replaces an undelivered older one
                headers["Topic"] = _b64u(hashlib.sha256(msg.tag.encode()).digest()[:24])
            r = httpx.post(endpoint, content=data, headers=headers, timeout=TIMEOUT_S)
        except Exception as exc:
            return Result(False, error=f"push service unreachable: {str(exc)[:200]}")
        if r.status_code in (200, 201, 202):
            return Result(True, provider_id=(r.headers.get("location") or "")[-120:] or None)
        txt = f"push service answered {r.status_code}: {r.text[:200]}"
        if r.status_code in (404, 410):
            return Result(False, error=txt, permanent=True)       # the browser unsubscribed / expired
        if r.status_code in (400, 401, 403, 413):
            return Result(False, error=txt, permanent=r.status_code in (403, 413))
        return Result(False, error=txt)                           # 429 / 5xx: try again later


class Email(Channel):
    name = "email"
    label = ("Email", "البريد الإلكتروني")

    def configured(self) -> bool:
        import report_mailer
        return report_mailer.configured()

    def send(self, target: dict, msg: Message) -> Result:
        import report_mailer
        to = report_mailer.recipients(target.get("email") or "")
        if not to:
            return Result(False, error="no valid email address", permanent=True)
        ok, mid, err = report_mailer.send(to, msg.subject or msg.title, msg.html or msg.body, msg.text or msg.body)
        return Result(ok, provider_id=mid or None, error=err, permanent=False)


class MobilePush(Channel):
    """Firebase Cloud Messaging HTTP v1 (Android and iOS through FCM)."""
    name = "mobile_push"
    label = ("Phone app", "تطبيق الهاتف")
    _token: Optional[str] = None
    _exp: float = 0.0
    _lock = threading.Lock()

    @staticmethod
    def account() -> Optional[dict]:
        raw = os.getenv("FCM_SERVICE_ACCOUNT", "").strip()
        path = os.getenv("FCM_SERVICE_ACCOUNT_FILE", "").strip()
        try:
            if not raw and path and os.path.isfile(path):
                with open(path, encoding="utf-8") as fh:
                    raw = fh.read()
            if not raw:
                return None
            if not raw.lstrip().startswith("{"):
                raw = base64.b64decode(raw + "=" * (-len(raw) % 4)).decode()
            acc = json.loads(raw)
            if not acc.get("client_email") or not acc.get("private_key"):
                return None
            acc.setdefault("project_id", os.getenv("FCM_PROJECT_ID", "").strip() or None)
            return acc if acc.get("project_id") else None
        except Exception as exc:
            log.warning("FCM_SERVICE_ACCOUNT unreadable: %s", str(exc)[:120])
            return None

    def configured(self) -> bool:
        return os.getenv("MOBILE_PUSH", "1").strip().lower() not in ("0", "false", "off", "no") and self.account() is not None

    def _access_token(self, acc: dict, force: bool = False) -> str:
        import httpx
        import jwt
        with self._lock:
            if not force and self._token and time.time() < self._exp - 120:
                return self._token
            now = int(time.time())
            assertion = jwt.encode({"iss": acc["client_email"], "scope": "https://www.googleapis.com/auth/firebase.messaging",
                                    "aud": acc.get("token_uri") or "https://oauth2.googleapis.com/token",
                                    "iat": now, "exp": now + 3600}, acc["private_key"], algorithm="RS256")
            r = httpx.post(acc.get("token_uri") or "https://oauth2.googleapis.com/token",
                           data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
                           timeout=TIMEOUT_S)
            r.raise_for_status()
            j = r.json()
            MobilePush._token, MobilePush._exp = j["access_token"], time.time() + int(j.get("expires_in") or 3600)
            return MobilePush._token

    def send(self, target: dict, msg: Message) -> Result:
        import httpx
        acc = self.account()
        if not acc:
            return Result(False, error="mobile push is not configured (FCM_SERVICE_ACCOUNT)")
        token = target.get("token")
        if not token:
            return Result(False, error="no device token", permanent=True)
        data = {k: str(v) for k, v in {"kind": msg.kind, "url": msg.url or "", "tag": msg.tag or "", **(msg.data or {})}.items()
                if v is not None}
        high = msg.urgency == "high"
        message = {
            "token": token,
            "notification": {"title": msg.title, "body": msg.body},
            "data": data,
            "android": {"priority": "HIGH" if high else "NORMAL", "ttl": f"{int(msg.ttl)}s",
                        "notification": {"channel_id": "urgent_alerts" if high else "updates", **({"tag": msg.tag} if msg.tag else {})}},
            "apns": {"headers": {"apns-priority": "10" if high else "5", "apns-expiration": str(int(time.time()) + int(msg.ttl)),
                                 **({"apns-collapse-id": msg.tag[:64]} if msg.tag else {})},
                     "payload": {"aps": {"sound": "default"}}},
        }
        url = f"https://fcm.googleapis.com/v1/projects/{acc['project_id']}/messages:send"
        try:
            for attempt in (0, 1):
                r = httpx.post(url, json={"message": message},
                               headers={"Authorization": f"Bearer {self._access_token(acc, force=attempt == 1)}"}, timeout=TIMEOUT_S)
                if r.status_code != 401:
                    break
        except Exception as exc:
            return Result(False, error=f"FCM unreachable: {str(exc)[:200]}")
        if 200 <= r.status_code < 300:
            try:
                return Result(True, provider_id=(r.json().get("name") or "")[-120:])
            except Exception:
                return Result(True)
        txt = f"FCM answered {r.status_code}: {r.text[:200]}"
        gone = r.status_code == 404 or "UNREGISTERED" in r.text or (r.status_code == 400 and "registration token" in r.text.lower())
        return Result(False, error=txt, permanent=gone)


class NotBuilt(Channel):
    """A channel with its place ready but no provider yet (no paid provider in
    this task). To add one: implement configured()/send() — targets come from
    profiles.phone — and add its toggle to notify_policy.CHANNELS."""

    def __init__(self, name: str, label: tuple):
        self.name, self.label = name, label


REGISTRY: dict = {c.name: c for c in (WebPush(), Email(), MobilePush(),
                                      NotBuilt("sms", ("SMS", "رسالة نصية")),
                                      NotBuilt("whatsapp", ("WhatsApp", "واتساب")))}


def channel(name: str) -> Channel:
    return REGISTRY[name]


def status() -> dict:
    return {n: c.configured() for n, c in REGISTRY.items()}
