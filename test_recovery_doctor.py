import copy
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import recovery_doctor as rd

BASE = {"bound": True, "enabled": True, "pending": 0, "active_subscriptions": 1,
        "diagnostics": {"healthy": True, "channel_ready": True, "subscription_active": True, "issues": []},
        "events": {"subscriptions": [{"status": "active", "refreshBefore": None}], "deliveries": {"failed": 8}}}
class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.status = copy.deepcopy(BASE)
    def test_healthy_history_is_not_current_failure(self):
        p = rd.plan(self.status)
        self.assertTrue(p["bridge_ready"])
        self.assertFalse(p["phone_delivery_verified"])
        self.assertFalse(p["proactive_send_verified"])
        self.assertEqual(p["historical_event_failures"], 8)
        self.assertEqual(p["notification_context"], "unknown")
    def test_pending_unread(self):
        self.status["pending"] = 1
        self.assertIn("list_pending_read_exact_owner_id_check_generation", rd.plan(self.status)["next_steps"])
    def test_uncertain_no_blind_resend(self):
        self.status["diagnostics"]["issues"] = [{"code":"reply_uncertain","error":"PRIVATE-MARKER", "message_id":"PRIVATE-ID"}]
        p = rd.plan(self.status)
        self.assertIn("inspect_send_status_never_blind_resend", p["next_steps"])
        self.assertNotIn("PRIVATE", json.dumps(p))
    def test_missing_subscription(self):
        del self.status["events"]["subscriptions"][0]["refreshBefore"]
        self.assertIn("verify_subscription_expiry_not_assume_permanent", rd.plan(self.status)["next_steps"])
    def test_expiry_seconds(self):
        self.status["events"]["subscriptions"][0]["refreshBefore"] = 1800001000
        self.assertIn("renew_same_subscription_if_supported", rd.plan(self.status, now=1800000000)["next_steps"])
    def test_duplicate(self):
        self.status["active_subscriptions"] = 2
        self.assertIn("inspect_existing_subscription_do_not_duplicate", rd.plan(self.status)["next_steps"])
    def test_unbound(self):
        self.status["bound"] = False
        self.assertFalse(rd.plan(self.status)["bridge_ready"])
    def test_context_required(self):
        self.status["diagnostics"]["issues"] = [{"code":"notification_context_required"}]
        self.assertIn("owner_send_dot_to_refresh_context_verify_new_reply", rd.plan(self.status)["next_steps"])
    def test_idle_threshold(self):
        for hours, expected in [(19,"recent"),(20,"renewal_due"),(24,"possibly_expired")]:
            self.assertEqual(rd.plan(self.status, now=100000, last_owner_message_at=100000-hours*3600)["notification_context"], expected)
        self.assertEqual(rd.plan(self.status, now=100000, last_owner_message_at=100001)["notification_context"], "unknown")
    def test_invalid_input(self):
        with patch("sys.stdin", io.StringIO("not json")), patch("sys.argv",["recovery_doctor.py"]), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rd.main(),2)
            self.assertEqual(json.loads(out.getvalue())["error"],"invalid_status_json")
    def test_entrypoint(self):
        with patch("sys.stdin", io.StringIO(json.dumps(self.status))), patch("sys.argv",["recovery_doctor.py"]), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rd.main(),0)
            self.assertTrue(json.loads(out.getvalue())["bridge_ready"])
    def test_incomplete_data_is_not_ready(self):
        self.assertFalse(rd.plan({})["bridge_ready"])

if __name__ == "__main__":
    unittest.main()
