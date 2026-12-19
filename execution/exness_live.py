"""Live signer and HTTP caller. Imported only when a real transport is built.

``cryptography`` is what the official Python example uses for Ed25519. It is pinned in
``requirements.txt`` and in the hash-locked ``requirements-ci.txt`` that Render installs.
Without it, building the live transport fails closed.
"""
import http.client
import json
from urllib.parse import urlsplit

from execution.broker_port import BrokerGuardError


def urllib_caller(method, url, headers, body, timeout=10):
    """Send one request. Header names stay exactly as signed.

    ``urllib.request`` retitles ``EXN-API-KEY`` to ``Exn-Api-Key`` in ``do_open``.
    The official signing notes say the transmitted headers must keep the EXN-* spelling.
    Redirects are not followed, so a signed header is never replayed to another host.
    """
    parts = urlsplit(url if isinstance(url, str) else "")
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise RuntimeError("URLError")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    factory = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = None
    try:
        conn = factory(parts.hostname, parts.port, timeout=timeout)
        conn.putrequest(method, path)
        for key, value in dict(headers or {}).items():
            conn.putheader(key, "" if value is None else str(value))
        raw_body = body or None
        if raw_body:
            conn.putheader("Content-Length", str(len(raw_body)))
        conn.endheaders(raw_body)
        response = conn.getresponse()
        raw = response.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeError, json.JSONDecodeError):
            payload = {}
        return response.status, payload if isinstance(payload, dict) else {}, dict(response.headers)
    except TimeoutError:
        raise RuntimeError("TimeoutError") from None
    except OSError as exc:
        name = type(exc).__name__
        if name == "timeout" or "timed out" in str(exc).lower():
            raise RuntimeError("TimeoutError") from None
        raise RuntimeError(f"URLError({name})" if name.isidentifier() else "URLError") from None
    except http.client.HTTPException:
        raise RuntimeError("URLError") from None
    finally:
        if conn is not None:
            conn.close()


def signer_from_env(env):
    secret = env.get("EXN_PRIVATE_KEY")
    if not isinstance(secret, str) or len(secret.strip()) < 32:
        raise BrokerGuardError("EXN_PRIVATE_KEY missing")
    text = secret.strip()

    def sign(payload):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
        except ImportError as exc:
            raise BrokerGuardError("cryptography_not_installed") from exc
        if "BEGIN" in text:
            key = load_pem_private_key(text.encode("utf-8"), password=None)
        else:
            raw = bytes.fromhex(text)
            seed = raw[:32]
            key = Ed25519PrivateKey.from_private_bytes(seed)
        return key.sign(payload)

    return sign
