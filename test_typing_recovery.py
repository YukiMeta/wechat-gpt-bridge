import unittest
from types import SimpleNamespace
from typing_recovery import patch_typing_indicator_recovery

try:
    from wechat_dot_bridge import typing as upstream_typing
except ImportError:
    upstream_typing = None

@unittest.skipUnless(upstream_typing, "requires pinned upstream runtime")
class TypingRecoveryTests(unittest.TestCase):
    def test_real_class_ticket_recovery_does_not_hide_start_or_stop_errors(self):
        cls = upstream_typing.TypingIndicator
        original = cls._observe
        try:
            self.assertIs(patch_typing_indicator_recovery(upstream_typing), cls)
            patched = cls._observe
            self.assertIs(patch_typing_indicator_recovery(upstream_typing)._observe, patched)
            indicator = cls(SimpleNamespace(clock=lambda: 1800000000), client=object())
            indicator._observe("ticket_failed")
            self.assertEqual(indicator.status()["last_error"], "ticket_failed")
            indicator._observe("ticket_ok")
            self.assertIsNone(indicator.status()["last_error"])
            for failure in ("start_failed", "stop_failed"):
                indicator._observe(failure)
                indicator._observe("ticket_ok")
                self.assertEqual(indicator.status()["last_error"], failure)
            indicator._observe("start_ok")
            self.assertIsNone(indicator.status()["last_error"])
            self.assertEqual(indicator.status()["outcomes"]["ticket_ok"], 3)
            self.assertEqual(indicator.status()["last_attempt_at"], 1800000000)
        finally:
            cls._observe = original
            del cls._wgb_ticket_recovery_patched

if __name__ == "__main__":
    unittest.main()
