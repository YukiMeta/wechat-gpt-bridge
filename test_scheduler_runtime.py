"""Real pinned Store/SDK fixtures for the single-connector scheduling extension."""
import tempfile
from pathlib import Path
import unittest
from vault_runtime import Vault, adapter_class
from scheduler_runtime import Scheduler, extend_adapter, queue_key

try:
    from wechat_dot_bridge.store import Store
    from wechat_dot_bridge.events import Events
    from wechat_dot_bridge.mcp import MCPServer
    HAS_UPSTREAM=True
except ImportError:
    HAS_UPSTREAM=False

@unittest.skipUnless(HAS_UPSTREAM,"requires pinned upstream")
class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.now=1800000000
        self.open()
        self.store.import_binding(dict(id="fixture-account",owner="fixture-owner",token="fixture-only",base_url="https://ilinkai.weixin.qq.com"))
        self.store.set_enabled(True)

    def open(self):
        self.store=Store(self.root/"bridge",clock=lambda:self.now)
        self.vault=Vault(self.root/"vault")
        self.s=Scheduler(self.vault,clock=lambda:self.now,enable_idle_warning=True)
        self.bridge=MCPServer(self.store,Events(self.store))
        self.adapter=extend_adapter(adapter_class(self.vault),self.s)(self.bridge)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def inbound(self,source="1"):
        self.store.ingest("fixture-account",[dict(source_id=source,peer="fixture-owner",text=".",created_at=self.now,context_token="fixture-context")],source)

    def request(self,name,**args):
        return self.adapter.handle({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}})

    def call(self,name,**args):
        return self.request(name,**args)["result"]["structuredContent"]

    def create(self,key="one",due=None):
        due=self.now+60 if due is None else due
        return self.call("reminder_create",key=key,text="fixture reminder",due_at=due,expires_at=due+300,confirmed_by_owner=True)

    def count(self):
        return self.store.db.execute("SELECT count(*) FROM notifications").fetchone()[0]

    def test_discovery_and_no_recipient(self):
        tools=self.adapter.handle({"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}})["result"]["tools"]
        names={t["name"] for t in tools}
        self.assertTrue({"notify_now","reminder_create","reminder_status","reminder_list","reminder_cancel","vault_return","read_weixin_message"}<=names)
        bad=self.request("notify_now",key="xx",text="fixture",expires_at=self.now+60,confirmed_by_owner=True,recipient="other")
        self.assertIn("error",bad)
        self.assertEqual(self.count(),0)

    def test_due_persists_and_idempotent(self):
        self.inbound()
        self.assertEqual(self.create()["state"],"pending")
        self.s.tick(self.bridge)
        self.assertEqual(self.count(),0)
        self.store.close()
        self.open()
        self.now+=60
        self.s.tick(self.bridge); self.s.tick(self.bridge)
        self.assertEqual(self.count(),1)
        status=self.call("reminder_status",key="one")
        self.assertEqual(status["delivery"]["status"],"queued")
        self.assertFalse(status["phone_receipt_verified"])

    def test_recover_crash_after_upstream_admission(self):
        self.inbound();self.create();self.now+=60
        scope=self.vault.scope(self.store._binding())
        with self.vault.db() as db:
            db.execute("UPDATE reminders SET state='admitting'")
        row=self.s._record(scope,"one")
        self.store.queue_notification(queue_key(scope,"one"),row["body"],row["expiry"])
        self.assertEqual(self.call("reminder_cancel",key="one",confirmed_by_owner=True)["error"],"already_submitted_or_terminal")
        self.store.close();self.open();self.s.tick(self.bridge)
        self.assertEqual(self.count(),1)
        self.assertEqual(self.call("reminder_status",key="one")["state"],"submitted")

    def test_missing_context_recovery_and_expiry(self):
        self.create("first");self.create("second")
        self.now+=60;self.s.tick(self.bridge)
        self.assertEqual(self.call("reminder_status",key="first")["error"],"fresh_context_required")
        self.now+=301;self.s.tick(self.bridge)
        self.assertEqual(self.call("reminder_status",key="first")["state"],"expired")
        self.inbound()
        self.s.tick(self.bridge)
        self.assertEqual(self.count(),0)

    def test_cancel_conflict_and_immediate_key(self):
        self.inbound();self.create("cancel")
        self.assertEqual(self.call("reminder_cancel",key="cancel",confirmed_by_owner=True)["state"],"cancelled")
        self.now+=60;self.s.tick(self.bridge);self.assertEqual(self.count(),0)
        args=dict(key="now",text="fixture",expires_at=self.now+60,confirmed_by_owner=True)
        first=self.call("notify_now",**args)
        self.now+=1
        again=self.call("notify_now",**args)
        self.assertEqual(first["notification_id"],again["notification_id"])
        self.assertEqual(self.count(),1)
        self.assertEqual(self.call("notify_now",**dict(args,text="different"))["error"],"key_conflict")

    def test_idle_warning_dedup_and_no_late_warning(self):
        self.inbound()
        self.now+=20*3600-1
        self.s.idle_warning(self.bridge);self.assertEqual(self.count(),0)
        self.now+=1
        self.s.idle_warning(self.bridge);self.s.idle_warning(self.bridge)
        self.assertEqual(self.count(),1)
        self.now+=4*3600
        self.s.idle_warning(self.bridge);self.assertEqual(self.count(),1)
        self.inbound("2")
        self.now+=24*3600
        self.s.idle_warning(self.bridge);self.assertEqual(self.count(),1)

    def test_uncertain_is_not_resent_even_after_restart(self):
        self.inbound();args=dict(key="uncertain",text="fixture",expires_at=self.now+600,confirmed_by_owner=True)
        initial=self.call("notify_now",**args)
        claimed=self.store.claim_send()
        self.assertIsNone(claimed["message_id"])
        self.assertEqual(claimed["peer"],"fixture-owner")
        self.store.finish_send(None,"uncertain","network_timeout",reply_id=claimed["reply_id"])
        self.store.close();self.open()
        again=self.call("notify_now",**args)
        self.assertEqual(again["notification_id"],initial["notification_id"])
        self.assertEqual(again["delivery"]["status"],"uncertain")
        self.assertIsNone(self.store.claim_send())
        self.assertEqual(self.count(),1)

    def test_other_binding_cannot_list_or_send_former_owners_reminders(self):
        self.inbound();self.create("old-owner")
        self.now+=60
        other=Store(self.root/"other-bridge",clock=lambda:self.now)
        try:
            other.import_binding(dict(id="fixture-other",owner="fixture-other-owner",token="fixture-only",base_url="https://ilinkai.weixin.qq.com"))
            other.set_enabled(True)
            other.ingest("fixture-other",[dict(source_id="1",peer="fixture-other-owner",text=".",created_at=self.now,context_token="fixture-only")],"1")
            bridge=MCPServer(other,Events(other))
            self.s.tick(bridge)
            self.assertEqual(other.db.execute("SELECT count(*) FROM notifications").fetchone()[0],0)
            listed=self.s.call(bridge,"reminder_list",{})["structuredContent"]
            self.assertEqual(listed["reminders"],[])
            checked=self.s.call(bridge,"reminder_status",{"key":"old-owner"})["structuredContent"]
            self.assertEqual(checked["error"],"unknown_reminder")
        finally:
            other.close()

    def test_status_does_not_expose_body_identity_or_context(self):
        self.inbound()
        self.create()
        status=self.call("reminder_status",key="one")
        listing=self.call("reminder_list")
        serialized=str(status)+str(listing)
        for confidential in ("fixture reminder","fixture-account","fixture-owner","fixture-context",str(self.root)):
            self.assertNotIn(confidential,serialized)

    def test_idle_warning_not_enabled_by_default(self):
        self.inbound()
        self.now+=20*3600
        default=Scheduler(self.vault,clock=lambda:self.now)
        default.idle_warning(self.bridge)
        self.assertEqual(self.count(),0)
