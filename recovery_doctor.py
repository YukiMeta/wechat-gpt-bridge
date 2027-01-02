"""Redacted, read-only recovery plan from a genuine bridge status JSON.

Input is kept in memory. Never prints IDs, paths, text, error details or credentials.
This is not a transport, a watchdog, an event consumer or a notification sender.
"""
import argparse
from datetime import datetime
import json
import math
import sys
import time

def count(value):
    return value if type(value) is int and value >= 0 else None

def mapping(value):
    return value if isinstance(value, dict) else {}

def plan(status, *, now=None, last_owner_message_at=None):
    now = time.time() if now is None else now
    d = mapping(status.get("diagnostics"))
    e = mapping(status.get("events"))
    issues = d.get("issues")
    issues = issues if isinstance(issues, list) else []
    codes = {i.get("code") for i in issues if isinstance(i, dict) and isinstance(i.get("code"), str)}
    steps = []
    pending = count(status.get("pending"))
    n = count(status.get("active_subscriptions"))
    if status.get("bound") is not True:
        steps.append("verify_binding_with_owner")
    if status.get("enabled") is not True or d.get("channel_ready") is not True:
        steps.append("check_existing_host_channel_do_not_start_second")
    if n != 1 or count(e.get("active_subscriptions")) != n or d.get("subscription_active") is not True:
        steps.append("inspect_existing_subscription_do_not_duplicate")
    subs = e.get("subscriptions")
    if n == 1 and isinstance(subs, list):
        live = [s for s in subs if isinstance(s, dict) and s.get("status") == "active"]
        if len(live) != 1 or "refreshBefore" not in live[0]:
            steps.append("verify_subscription_expiry_not_assume_permanent")
        elif live[0]["refreshBefore"] is not None:
            deadline = live[0]["refreshBefore"]
            try:
                # Pinned upstream Events.status uses ISO 8601 UTC, not epoch.
                if not isinstance(deadline, str):
                    raise ValueError()
                moment = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
                if moment.tzinfo is None:
                    raise ValueError()
                expires = moment.timestamp()
                if not math.isfinite(expires) or expires <= 0:
                    raise ValueError()
                if expires <= now + 3600:
                    steps.append("renew_same_subscription_if_supported")
            except (ValueError, OverflowError, OSError):
                steps.append("verify_subscription_expiry_not_assume_permanent")
    elif n == 1:
        steps.append("verify_subscription_expiry_not_assume_permanent")
    if pending is None:
        steps.append("verify_pending_count")
    elif pending or codes & {"event_delivery_failed", "message_unread", "processing_stalled"}:
        steps.append("list_pending_read_exact_owner_id_check_generation")
    if codes & {"reply_uncertain", "notification_uncertain", "notification_partial"}:
        steps.append("inspect_send_status_never_blind_resend")
    if codes & {"reply_context_required", "notification_context_required"}:
        steps.append("owner_send_dot_to_refresh_context_verify_new_reply")
    if codes & {"reply_auth_required", "notification_auth_required"}:
        steps.append("owner_verify_binding_before_relogin")
    if codes & {"reply_failed", "notification_failed", "notification_expired", "notification_stalled"}:
        steps.append("inspect_existing_operation_before_authorized_retry")
    if d.get("healthy") is not True:
        steps.append("review_local_diagnostics_without_publishing_logs")
    if last_owner_message_at is None:
        context = "unknown"
    elif (not isinstance(last_owner_message_at, (int, float))
          or isinstance(last_owner_message_at, bool)
          or not math.isfinite(last_owner_message_at)
          or not 0 <= last_owner_message_at <= now):
        context = "unknown"
    elif now-last_owner_message_at >= 86400:
        context = "possibly_expired"
    elif now-last_owner_message_at >= 72000:
        context = "renewal_due"
    else:
        context = "recent"
    # Historical failed deliveries do not prove current loss. Do not treat them
    # as pending or restart the service just because the counter is nonzero.
    historical = count(mapping(e.get("deliveries")).get("failed"))
    return {
        "bridge_ready": not steps,
        "phone_delivery_verified": False,
        "proactive_send_verified": False,
        "notification_context": context,
        "notification_next_step": "owner_send_single_dot_refresh" if context in {"renewal_due", "possibly_expired"} else "check_actual_send_status",
        "pending_count": pending,
        "historical_event_failures": historical,
        "next_steps": steps or ["owner_confirm_unique_text_reply_on_phone"],
    }

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--last-owner-message-at", type=float, help="Verified owner inbound Unix seconds; omit when unknown.")
    args = parser.parse_args()
    try:
        status = json.load(sys.stdin)
        if not isinstance(status, dict):
            raise ValueError()
        result = plan(status, last_owner_message_at=args.last_owner_message_at)
    except (ValueError, TypeError, OSError):
        print(json.dumps({"error":"invalid_status_json","bridge_ready":False}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["bridge_ready"] else 2

if __name__ == "__main__":
    sys.exit(main())
