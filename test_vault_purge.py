"""Synthetic real Store/SDK regression tests for explicit local purge."""
import test_vault_runtime as fixture
from vault_runtime import Vault, adapter_class
import unittest

@unittest.skipUnless(fixture.HAS_UPSTREAM, "requires pinned upstream")
class PurgeTests(unittest.TestCase):
    setUp = fixture.VaultTests.setUp
    tearDown = fixture.VaultTests.tearDown
    inbound = fixture.VaultTests.inbound
    request = fixture.VaultTests.request
    call = fixture.VaultTests.call
    save = fixture.VaultTests.save
    def test_purge_requires_owner_confirmation_trash_and_revision(self):
        mid, aid, saved = self.save()
        args = dict(record_type="file",record_id=saved["vault_id"],expected_revision=1)
        self.assertIn("error", self.request("tools/call", {"name":"vault_purge","arguments":dict(args,confirmed_by_owner=False)}))
        self.assertTrue(self.call("vault_purge", confirmed_by_owner=True, **args)["isError"])
        self.call("vault_trash",vault_id=saved["vault_id"],expected_revision=1,confirmed_by_owner=True)
        self.assertTrue(self.call("vault_purge",confirmed_by_owner=True,**args)["isError"])
        args["expected_revision"]=2
        self.assertFalse(self.call("vault_purge",confirmed_by_owner=True,**args)["isError"])
        self.assertEqual(self.call("vault_status")["structuredContent"]["total_bytes"],0)
        self.assertEqual(self.call("vault_search",state="trash")["structuredContent"]["items"],[])
        self.vault=Vault(self.root/"vault")
        self.adapter=adapter_class(self.vault)(self.bridge)
        self.assertFalse(self.call("vault_purge",confirmed_by_owner=True,**args)["isError"])
        self.assertTrue(self.call("vault_save",message_id=mid,attachment_id=aid,tags=["blue"])["isError"])

    def test_shared_blob_purge_preserves_other_item_and_owner(self):
        _, _, saved=self.save()
        mid,aid=self.inbound("2")
        other=self.call("vault_save",message_id=mid,attachment_id=aid,tags=["duplicate"])["structuredContent"]
        scope=self.vault.scope(self.store.get_binding())
        path=self.vault.blob(scope,saved["date_utc"],saved["sha256"])
        self.assertTrue(path.exists())
        for item in (saved,other):
            self.call("vault_trash",vault_id=item["vault_id"],expected_revision=1,confirmed_by_owner=True)
            foreign=self.vault.scope({"id":"test-account","owner":"different"})
            with self.assertRaises(Exception):
                self.vault.purge(foreign,"file",item["vault_id"],2,True)
            self.assertFalse(self.call("vault_purge",record_type="file",record_id=item["vault_id"],
                                       expected_revision=2,confirmed_by_owner=True)["isError"])
            self.assertEqual(path.exists(),item is saved)

    def test_purge_note_requires_trash_and_leaves_source(self):
        _,_,saved=self.save()
        note=dict(note_id="notetest",expected_revision=0,title="Synthetic",text="Note",sources=[{"vault_id":saved["vault_id"],"expected_revision":1}],confirmed_by_owner=True)
        self.assertFalse(self.call("vault_note_save",**note)["isError"])
        self.assertTrue(self.call("vault_purge",record_type="note",record_id="notetest",expected_revision=1,confirmed_by_owner=True)["isError"])
        self.assertFalse(self.call("vault_note_set_state",note_id="notetest",expected_revision=1,state="trash",confirmed_by_owner=True)["isError"])
        self.assertFalse(self.call("vault_purge",record_type="note",record_id="notetest",expected_revision=2,confirmed_by_owner=True)["isError"])
        self.assertTrue(self.call("vault_note_save",**note)["isError"])
        self.assertEqual(self.call("vault_status")["structuredContent"]["files"],1)
        self.vault=Vault(self.root/"vault")
        self.adapter=adapter_class(self.vault)(self.bridge)
        with self.vault.db() as db:
            scope=self.vault.scope(self.store.get_binding())
            self.assertEqual(tuple(db.execute("SELECT owner_scope,vault_id FROM summary_suppressed_sources").fetchone()),
                             (scope,saved["vault_id"]))
        self.assertFalse(self.call("vault_trash",vault_id=saved["vault_id"],expected_revision=1,confirmed_by_owner=True)["isError"])
        self.assertFalse(self.call("vault_purge",record_type="file",record_id=saved["vault_id"],expected_revision=2,confirmed_by_owner=True)["isError"])
        with self.vault.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM summary_suppressed_sources").fetchone())

    def test_disabled_binding_disallows_search_and_purge(self):
        _,_,saved=self.save()
        self.store.set_enabled(False)
        self.assertTrue(self.call("vault_search",query="蓝色")["isError"])
        self.assertTrue(self.call("vault_preview",vault_id=saved["vault_id"])["isError"])
