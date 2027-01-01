"""Account label for Floor logs. Never reads secrets, hosts or account ids."""
from contextvars import ContextVar
import logging
import os
import re
import sys


ROLE = "AI_FLOOR_ACCOUNT_ROLE"
_ACCOUNT = ContextVar("ai_floor_account", default=None)
_FILTER_LOGGERS = ("ai_floor.session_combo", "ai_floor.exness", "ai_floor.exness_brakes")
_INSTALLED = False
_UNSAFE = re.compile(
    r"(https?://|www\.|://|token|api[_-]?key|bearer\s|password|secret|"
    r"account[_-]?id|[A-Za-z0-9.-]+\.(?:com|net|org|io|local)\b)",
    re.IGNORECASE)


def in_dashboard_process(argv=None):
    """True in the Streamlit panel process. That process has no single account role."""
    args = [str(item) for item in (sys.argv if argv is None else argv)]
    if not args:
        return False
    head = args[0].replace("\\", "/").lower()
    if head.endswith("/streamlit") or head.endswith("/streamlit/__main__.py") or head == "streamlit":
        return True
    lowered = [item.lower() for item in args]
    return "streamlit" in lowered and "run" in lowered


def account_role(env=None, broker=None):
    """``cuenta2`` only when the role is exactly that; otherwise ``cuenta1``."""
    source = env
    if source is None and broker is not None:
        source = getattr(broker, "_env", None)
    if source is None:
        cached = _ACCOUNT.get()
        if cached in ("cuenta1", "cuenta2"):
            return cached
        source = os.environ
    try:
        role = str(source.get(ROLE) or "")
    except Exception:  # noqa: BLE001 - a broken mapping stays on cuenta1
        role = ""
    return "cuenta2" if role == "cuenta2" else "cuenta1"


def set_account_context(env=None, broker=None):
    """Remember the process account for later log lines. Safe to call often."""
    _ACCOUNT.set(account_role(env=env, broker=broker))
    return _ACCOUNT.get()


def safe_error_text(exc):
    """Short sanitized cause. URLs, hosts, tokens and account ids become ``none``."""
    from execution.exness_client import safe_detail
    try:
        text = safe_detail(exc)
    except Exception:  # noqa: BLE001
        return "none"
    if not text or text == "none":
        return "none"
    if len(text) > 80 or " " in text or "/" in text or _UNSAFE.search(text):
        return "none"
    return text


class AccountFilter(logging.Filter):
    """Append ``account=cuenta1|cuenta2`` when the line does not already carry it."""

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a bad record still logs
            return True
        if "account=" in message:
            return True
        # Least invasive panel fix: leave the line untagged. The dashboard can
        # show cuenta 1 or cuenta 2, so cuenta1/cuenta2/panel would all be wrong
        # or would rewrite every panel line.
        if in_dashboard_process():
            return True
        record.msg = "%s account=%s" % (message, account_role())
        record.args = ()
        return True


def install_account_filter():
    """Idempotent. Combo, protection, brake and Exness session lines gain ``account=``."""
    global _INSTALLED
    if _INSTALLED:
        return
    filt = AccountFilter()
    for name in _FILTER_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(item, AccountFilter) for item in logger.filters):
            logger.addFilter(filt)
    _INSTALLED = True
