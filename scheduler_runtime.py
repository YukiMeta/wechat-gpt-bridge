"""Explicit owner-only notification scheduling on the existing bridge worker.

No model API, recipient selection, native chat scraping or second consumer.
Cloud Dot automation can call notify_now for dynamic digests. Local one-shot
reminders survive process restarts in the private vault database.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time

KEY = {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{1,100}$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 2000}
STAMP = {"type": "integer", "minimum": 1}
CONFIRM = {"type": "boolean", "const": True}
RETRYABLE_ADMISSION = {"fresh_context_required", "send_queue_full",
                       "notification_budget_exceeded", "account_disabled",
                       "database_unavailable"}


def tool(name, description, props, required, readonly):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": props,
                            "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": readonly, "idempotentHint": True,
                            "destructiveHint": name == "reminder_cancel",
                            "openWorldHint": not readonly}}


TOOLS = [
    tool("notify_now", "Submit owner-authorized proactive text to the currently bound private WeChat owner only. Stable key and absolute Unix expiry must stay identical on retry. No message_id, recipient, or attachment. Accepted means WeChat server accepted, NOT phone receipt. Never resend uncertain or failed delivery under a new key. Dynamic scheduled Dot tasks may use this only under the owner's standing authorization.",
         {"key":KEY,"text":TEXT,"expires_at":STAMP,"confirmed_by_owner":CONFIRM},
         ["key","text","expires_at","confirmed_by_owner"],False),
    tool("reminder_create", "Create a one-shot local text reminder only after the owner explicitly confirms exact text, time and expiry. due_at/expires_at are UTC Unix seconds; translate owner's local timezone before confirming. Use stable unique key. This does not wake a cloud agent or generate a summary. Dynamic recurring tasks belong to Dot scheduler and call notify_now with unique per-occurrence keys.",
         {"key":KEY,"text":TEXT,"due_at":STAMP,"expires_at":STAMP,"confirmed_by_owner":CONFIRM},
         ["key","text","due_at","expires_at","confirmed_by_owner"],False),
    tool("reminder_status", "Inspect one owner-scoped reminder or immediate notification by its stable key. Phone receipt is never inferred. No recipient lookup or message content returned.",
         {"key":KEY},["key"],True),
    tool("reminder_cancel", "Cancel one owner-confirmed local reminder before submission only. Cannot recall a submitted or accepted notification.",
         {"key":KEY,"confirmed_by_owner":CONFIRM},["key","confirmed_by_owner"],False),
    tool("reminder_list", "List this owner's recent local reminders (up to 20), no text or private identity. Query exact key for delivery status. Never inspect other owners.",
         {},[],True),
]


class SchedulerError(Exception):
    pass


def validate(args):
    if args.get("confirmed_by_owner") is not True:
        raise SchedulerError("owner_confirmation_required")
    key = args["key"]
    if not isinstance(key,str) or not re.fullmatch(KEY["pattern"],key):
        raise SchedulerError("invalid_key")
    if "text" in args:
        if not isinstance(args["text"],str) or not args["text"].strip() or len(args["text"]) > 2000:
            raise SchedulerError("invalid_text")
        try:
            args["text"].encode("utf-8")
        except UnicodeError:
            raise SchedulerError("invalid_text") from None


def queue_key(scope,key):
    # Internal stable namespace, distinct from other integrations' keys.
    return "wgbreminder:" + hashlib.sha256(json.dumps([scope,key]).encode()).hexdigest()


class Scheduler:
    def __init__(self,vault,clock=time.time,enable_idle_warning=False):
        self.vault,self.clock=vault,clock
        self.enable_idle_warning=enable_idle_warning
        with vault.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS reminders (
                owner_scope TEXT NOT NULL, key TEXT NOT NULL, body TEXT NOT NULL,
                due INTEGER NOT NULL, expiry INTEGER NOT NULL,
                state TEXT NOT NULL, notification_id TEXT, error TEXT,
                PRIMARY KEY(owner_scope,key))""")

    def _scope(self, bridge):
        binding=bridge.store._binding()
        if not binding["enabled"] or binding["status"]!="ready":
            raise SchedulerError("account_disabled")
        return self.vault.scope(binding)

    def _record(self,scope,key):
        with self.vault.db() as db:
            row=db.execute("SELECT * FROM reminders WHERE owner_scope=? AND key=?",(scope,key)).fetchone()
            if row is None:
                raise SchedulerError("unknown_reminder")
            return dict(row)

    @staticmethod
    def _view(row,bridge):
        value={"key":row["key"],"due_at":row["due"],"expires_at":row["expiry"],
               "state":row["state"],"error":row["error"],"phone_receipt_verified":False}
        if row["notification_id"]:
            value["notification_id"]=row["notification_id"]
            value["delivery"]=bridge.store.notification_status(row["notification_id"])
        return value

    def create(self,bridge,scope,args,immediate=False):
        validate(args)
        now=int(self.clock())
        due=args.get("due_at", now)
        expiry=args["expires_at"]
        key=args["key"]
        # A repeated immediate call preserves its original due time even after restart.
        with self.vault.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM reminders WHERE owner_scope=? AND key=?",(scope,key)).fetchone()
            if row:
                if (row["body"]!=args["text"] or row["expiry"]!=expiry
                    or (not immediate and row["due"]!=due)):
                    raise SchedulerError("key_conflict")
            else:
                if (type(due) is not int or type(expiry) is not int
                    or not now<=due<=now+30*86400 or not due<expiry<=due+86400):
                    raise SchedulerError("invalid_schedule_window")
                if db.execute("SELECT count(*) FROM reminders WHERE owner_scope=?",(scope,)).fetchone()[0]>=500:
                    raise SchedulerError("reminder_quota_full")
                db.execute("INSERT INTO reminders VALUES(?,?,?,?,?,'pending',NULL,NULL)",
                           (scope,key,args["text"],due,expiry))
        if immediate:
            self.tick(bridge,key=key)
        return self._view(self._record(scope,key),bridge)

    def cancel(self,bridge,scope,args):
        validate(args)
        with self.vault.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT state FROM reminders WHERE owner_scope=? AND key=?",(scope,args["key"])).fetchone()
            if not row:
                raise SchedulerError("unknown_reminder")
            if row["state"] not in ("pending","cancelled"):
                raise SchedulerError("already_submitted_or_terminal")
            db.execute("UPDATE reminders SET state='cancelled' WHERE owner_scope=? AND key=?",
                       (scope,args["key"]))
        return self._view(self._record(scope,args["key"]),bridge)

    def tick(self,bridge,key=None):
        from wechat_dot_bridge.errors import BridgeError
        # The single bridge Store lock serializes same-process admission,
        # cancellation and rebinding. Never open a second transport or store.
        with bridge.store.lock:
            try: scope=self._scope(bridge)
            except (SchedulerError,BridgeError): return
            now=int(self.clock())
            with self.vault.db() as db:
                sql="SELECT * FROM reminders WHERE owner_scope=? AND state IN ('pending','admitting') AND due<=?"
                params=[scope,now]
                if key is not None:
                    sql+=" AND key=?"; params.append(key)
                rows=db.execute(sql+" ORDER BY due,key LIMIT 20",params).fetchall()
            for row in rows:
                state,error,nid="pending",None,None
                # Persist admission intent before calling the other database.
                # A crash here makes cancellation conservatively unavailable until
                # the same-key recovery completes; no false cancelled receipt.
                with self.vault.db() as db:
                    db.execute("UPDATE reminders SET state='admitting' WHERE owner_scope=? AND key=?",(scope,row["key"]))
                # Always try exactly the same key/body/expiry, even after expiry.
                # Upstream first resolves an existing idempotency key, so a
                # crash after enqueue but before receipt never submits twice.
                try:
                    receipt=bridge.store.queue_notification(queue_key(scope,row["key"]),row["body"],row["expiry"])
                    nid,state=receipt["id"],"submitted"
                    bridge._wake("send")
                except BridgeError as exc:
                    if exc.code=="notification_expired" or now>=row["expiry"]:
                        state,error="expired","notification_expired"
                    elif exc.code in RETRYABLE_ADMISSION:
                        error=exc.code
                    else:
                        state,error="blocked","notification_admission_failed"
                with self.vault.db() as db:
                    db.execute("UPDATE reminders SET state=?,notification_id=?,error=? WHERE owner_scope=? AND key=?",
                               (state,nid,error,scope,row["key"]))

    def idle_warning(self,bridge):
        """Optional single warning per context, before the documented 24h risk.
        
        Time since local context receipt is a heuristic, not a guaranteed
        platform deadline. Do not send after the window or on unknown age.
        """
        from wechat_dot_bridge.errors import BridgeError
        if not self.enable_idle_warning:
            return
        with bridge.store.lock:
            try:
                scope=self._scope(bridge)
                binding=bridge.store._binding()
                context=bridge.store._latest_context(binding)
                if context is None: return
                row=bridge.store._message(context["id"],binding)
                stamp=row["created_at"]
                age=self.clock()-stamp
                if not 20*3600<=age<24*3600:
                    return
                key="wgbidle:"+hashlib.sha256(json.dumps([scope,context["id"]]).encode()).hexdigest()
                receipt=bridge.store.queue_notification(key,
                    "微信会话可能即将失效。如需继续接收定时提醒，请单独发送英文句点 . 刷新会话。",
                    int(stamp+24*3600))
                if receipt["status"]=="queued":
                    bridge._wake("send")
            except (SchedulerError,BridgeError):
                # No alternate send or new key; one context, one warning.
                return

    def call(self,bridge,name,args):
        from wechat_dot_bridge.errors import BridgeError
        with bridge.store.lock:
            try:
                scope=self._scope(bridge)
                if name=="notify_now": value=self.create(bridge,scope,args,True)
                elif name=="reminder_create": value=self.create(bridge,scope,args)
                elif name=="reminder_status": value=self._view(self._record(scope,args["key"]),bridge)
                elif name=="reminder_cancel": value=self.cancel(bridge,scope,args)
                elif name=="reminder_list":
                    with self.vault.db() as db:
                        rows=db.execute("SELECT key,due,expiry,state,error FROM reminders WHERE owner_scope=? ORDER BY due DESC,key LIMIT 20",(scope,)).fetchall()
                    value={"reminders":[dict(row) for row in rows]}
                else: raise SchedulerError("unknown_tool")
                failed=False
            except SchedulerError as exc:
                value,failed={"error":str(exc)},True
            except BridgeError as exc:
                value,failed={"error":bridge._safe_reason(exc.code)},True
            except (sqlite3.Error,OSError,ValueError):
                value,failed={"error":"reminder_operation_failed"},True
            return {"structuredContent":value,"content":[{"type":"text","text":json.dumps(value,ensure_ascii=False)}],"isError":failed}


def extend_adapter(base,scheduler):
    """Composable extension of the one existing private MCP; opt-in at startup."""
    import anyio
    import mcp_types as types
    from jsonschema import Draft202012Validator
    from wechat_dot_bridge.errors import BridgeError
    schemas={t["name"]:t["inputSchema"] for t in TOOLS}
    class SchedulerAdapter(base):
        async def _list_tools(self,ctx,params):
            result=await super()._list_tools(ctx,params)
            return result.model_copy(update={"tools":[*result.tools,*(types.Tool.model_validate(t) for t in TOOLS)]})

        async def _call_tool(self,ctx,params):
            if params.name not in schemas:
                return await super()._call_tool(ctx,params)
            raw=dict(ctx.params or {})
            args=raw.get("arguments",{})
            if set(raw)-{"name","arguments","_meta"} or not Draft202012Validator(schemas[params.name]).is_valid(args):
                raise BridgeError("invalid_params")
            value=await anyio.to_thread.run_sync(scheduler.call,self.bridge,params.name,args)
            return types.CallToolResult.model_validate(value)

        async def _pump(self):
            while True:
                try:
                    await anyio.to_thread.run_sync(scheduler.tick,self.bridge)
                    await anyio.to_thread.run_sync(scheduler.idle_warning,self.bridge)
                except (OSError,sqlite3.Error):
                    # Retain pending rows and retry later, without logging text.
                    pass
                await anyio.sleep(30)

        async def run_stdio(self):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(self._pump)
                try:
                    await super().run_stdio()
                finally:
                    tasks.cancel_scope.cancel()
    return SchedulerAdapter
