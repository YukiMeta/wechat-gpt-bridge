"""Scoped process-only repair of stale prewarm typing diagnostics.

Applies to the pinned MIT upstream (see prepare_runtime.REVISION). It changes
only observation bookkeeping, not ticket requests, send timing or delivery.
The upstream checkout is never modified. Upstream notices remain required.
"""
def patch_typing_indicator_recovery(typing_module):
    cls = typing_module.TypingIndicator
    if getattr(cls, "_wgb_ticket_recovery_patched", False):
        return cls

    def _observe(self, outcome):
        # Preserve the exact pinned upstream bookkeeping under the same lock.
        # A later successful prewarm clears only a previous ticket failure.
        with self.lock:
            self.outcomes[outcome] = self.outcomes.get(outcome, 0) + 1
            self.last_attempt_at = self.store.clock()
            if outcome.endswith("_failed"):
                self.last_error = outcome
            elif outcome == "start_ok" or (outcome == "ticket_ok" and self.last_error == "ticket_failed"):
                self.last_error = None

    cls._observe = _observe
    cls._wgb_ticket_recovery_patched = True
    return cls
