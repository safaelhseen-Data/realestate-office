"""Helpers for talking to n8n: phone normalisation, message rendering,
HMAC-signed outgoing POST and verification of incoming calls."""
import hashlib
import hmac
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

MAX_BODY = 64 * 1024


def normalize_phone(raw):
    """Return a Saudi mobile number as 9665XXXXXXXX, or '' if it isn't one."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("966"):
        rest = digits[3:]
        if rest.startswith("0"):
            rest = rest[1:]
    elif digits.startswith("05") and len(digits) == 10:
        rest = digits[1:]
    elif digits.startswith("5") and len(digits) == 9:
        rest = digits
    else:
        return ""
    return "966" + rest if re.fullmatch(r"5\d{8}", rest) else ""


def render(template, values):
    """Replace {key} with values[key]; unknown keys are left untouched."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), template)


def sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(secret, body, header_value):
    if not secret or not header_value:
        return False
    return hmac.compare_digest(sign(secret, body), header_value.strip())


def post_to_n8n(url, secret, payload, timeout=15):
    """POST signed JSON to n8n. Returns (ok, message)."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json; charset=utf-8",
        "X-Signature": sign(secret, body),
    })
    try:
        with urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            return (200 <= status < 300), f"HTTP {status}"
    except HTTPError as e:
        return False, f"n8n رفض الطلب (HTTP {e.code}). تأكدي أن الـ workflow مفعّل (Active) وأن الرابط صحيح."
    except (URLError, TimeoutError, OSError) as e:
        return False, f"تعذّر الوصول إلى n8n: {getattr(e, 'reason', e)}"
