from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl, urlencode


def validate_init_data(init_data: str, bot_token: str, *, max_age_seconds: int = 86400) -> dict | None:
    """
    Verify Telegram Mini App `initData` using HMAC-SHA256 as specified by Telegram docs.
    Returns parsed fields (with `user` decoded from JSON if present), or None if invalid.
    """
    if not init_data or not bot_token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        return None

    auth_date_raw = pairs.get("auth_date")
    if max_age_seconds > 0 and auth_date_raw and auth_date_raw.isdigit():
        if time.time() - int(auth_date_raw) > max_age_seconds:
            return None

    result: dict[str, object] = dict(pairs)
    if "user" in pairs and isinstance(pairs["user"], str):
        try:
            result["user"] = json.loads(pairs["user"])
        except json.JSONDecodeError:
            return None
    return result


def build_test_init_data(user_dict: dict, bot_token: str, *, auth_date: int | None = None) -> str:
    """Build a valid signed Telegram initData query string for automated tests."""
    ts = auth_date if auth_date is not None else int(time.time())
    pairs = {
        "auth_date": str(ts),
        "query_id": "AAEAAAE",
        "user": json.dumps(user_dict, ensure_ascii=False, separators=(",", ":")),
    }
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    pairs["hash"] = sig
    return urlencode(pairs)
