import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import admin_database
import admin_panel
import vip_membership


class RetryAfter(Exception):
    pass


class FakeBot:
    def __init__(self):
        self.calls=[]
        self.fail_send=False
        self.fail_after_accept=False
        self.fail_revoke=False
    async def create_chat_invite_link(self,**kwargs):
        self.calls.append(("create",kwargs))
        return SimpleNamespace(invite_link="https://t.me/+ONE_TIME_TEST_LINK")
    async def send_message(self,**kwargs):
        self.calls.append(("send",kwargs))
        if self.fail_after_accept: raise RuntimeError("response lost after remote acceptance")
        if self.fail_send: raise RetryAfter("Telegram rate limit")
    async def approve_chat_join_request(self,**kwargs):
        self.calls.append(("approve",kwargs))
    async def decline_chat_join_request(self,**kwargs):
        self.calls.append(("decline",kwargs))
    async def revoke_chat_invite_link(self,**kwargs):
        self.calls.append(("revoke",kwargs))
        if self.fail_revoke: raise RuntimeError("revoke failed")
    async def ban_chat_member(self,**kwargs):
        self.calls.append(("ban",kwargs))
    async def unban_chat_member(self,**kwargs):
        self.calls.append(("unban",kwargs))


class VipMembershipTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=str(Path(self.tmp.name)/"vip.sqlite3")
        self.old_db_env=os.environ.get("GOLD_AI_ADMIN_DB_PATH")
        os.environ["GOLD_AI_ADMIN_DB_PATH"]=self.db
        admin_database.init_db(self.db)
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO admins(telegram_id,role,is_active) VALUES(9001,'owner',1)")
            conn.execute("INSERT INTO users(telegram_id) VALUES(7001)")
            conn.execute("INSERT INTO subscriptions(telegram_id,package_code,starts_at_utc,ends_at_utc,status) VALUES(7001,'monthly',?,?,'active')",
                ((datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),
                 (datetime.now(timezone.utc)+timedelta(days=30)).isoformat()))
            sub_id=conn.execute("SELECT id FROM subscriptions WHERE telegram_id=7001").fetchone()["id"]
            conn.execute("INSERT INTO vip_membership_actions(action_key,subscription_id,telegram_id,action_type,status,available_at_utc) VALUES(?,?,?,'create_invite','pending',?)",
                (f"vip:{sub_id}:create_invite",sub_id,7001,datetime.now(timezone.utc).isoformat()))
            self.subscription_id=sub_id

    def tearDown(self):
        if self.old_db_env is None:
            os.environ.pop("GOLD_AI_ADMIN_DB_PATH",None)
        else:
            os.environ["GOLD_AI_ADMIN_DB_PATH"]=self.old_db_env
        self.tmp.cleanup()


    def test_expired_link_created_lease_becomes_uncertain_and_is_not_reclaimed(self):
        claimed=vip_membership.claim_next_action(db_path=self.db,lease_seconds=90)
        self.assertIsNotNone(claimed)
        future=(datetime.now(timezone.utc)+timedelta(seconds=120)).isoformat()
        with admin_database.connect(self.db) as conn:
            conn.execute("""UPDATE vip_membership_actions
                SET status='link_created',invite_link=?,lease_until_utc=?
                WHERE id=?""",("https://t.me/+ONE_TIME_TEST_LINK",future,claimed["id"]))
        self.assertIsNone(vip_membership.claim_next_action(db_path=self.db))
        past=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        with admin_database.connect(self.db) as conn:
            conn.execute("UPDATE vip_membership_actions SET lease_until_utc=? WHERE id=?",
                (past,claimed["id"]))
        self.assertIsNone(vip_membership.claim_next_action(db_path=self.db))
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status,last_error FROM vip_membership_actions WHERE id=?",
                (claimed["id"],)).fetchone()
        self.assertEqual(action["status"],"uncertain")
        self.assertIn("outcome unknown",action["last_error"])


    def test_expired_sending_invite_with_known_link_becomes_uncertain(self):
        claimed=vip_membership.claim_next_action(db_path=self.db)
        self.assertIsNotNone(claimed)
        past=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        with admin_database.connect(self.db) as conn:
            conn.execute("""UPDATE vip_membership_actions SET invite_link=?,lease_until_utc=?
                WHERE id=?""",("https://t.me/+KNOWN_LINK",past,claimed["id"]))
        self.assertIsNone(vip_membership.claim_next_action(db_path=self.db))
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT status,last_error FROM vip_membership_actions WHERE id=?",
                (claimed["id"],)).fetchone()
        self.assertEqual(row["status"],"uncertain")
        self.assertIn("outcome unknown",row["last_error"])

    def test_inactive_subscription_retry_revokes_and_clears_saved_invite(self):
        invite="https://t.me/+STALE_RETRY_LINK"
        with admin_database.connect(self.db) as conn:
            conn.execute("""UPDATE subscriptions SET status='cancelled' WHERE id=?""",
                (self.subscription_id,))
            conn.execute("""UPDATE vip_membership_actions SET status='retryable',
                invite_link=?,invite_expires_at_utc=?,available_at_utc=?
                WHERE action_type='create_invite'""",
                (invite,(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),
                 datetime.now(timezone.utc).isoformat()))
            conn.execute("""INSERT INTO vip_memberships(
                telegram_id,subscription_id,invite_link,invite_expires_at_utc,status
            ) VALUES(7001,?,?,?,'pending_invite')""",
                (self.subscription_id,invite,
                 (datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()))
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"skipped_inactive_subscription")
        self.assertEqual([name for name,_ in bot.calls],["revoke"])
        with admin_database.connect(self.db) as conn:
            action=conn.execute("""SELECT status,invite_link,invite_expires_at_utc,last_error
                FROM vip_membership_actions WHERE action_type='create_invite'""").fetchone()
            member=conn.execute("""SELECT invite_link,invite_expires_at_utc
                FROM vip_memberships WHERE telegram_id=7001""").fetchone()
        self.assertEqual(action["status"],"done")
        self.assertIsNone(action["invite_link"])
        self.assertIsNone(action["invite_expires_at_utc"])
        self.assertIsNone(action["last_error"])
        self.assertIsNone(member["invite_link"])
        self.assertIsNone(member["invite_expires_at_utc"])

    def test_inactive_subscription_revoke_failure_is_flagged_for_manual_review(self):
        invite="https://t.me/+REVOKE_FAILURE_LINK"
        with admin_database.connect(self.db) as conn:
            conn.execute("UPDATE subscriptions SET status='cancelled' WHERE id=?",
                (self.subscription_id,))
            conn.execute("""UPDATE vip_membership_actions SET status='retryable',
                invite_link=?,invite_expires_at_utc=?,available_at_utc=?
                WHERE action_type='create_invite'""",
                (invite,(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),
                 datetime.now(timezone.utc).isoformat()))
            conn.execute("""INSERT INTO vip_memberships(
                telegram_id,subscription_id,invite_link,invite_expires_at_utc,status
            ) VALUES(7001,?,?,?,'pending_invite')""",
                (self.subscription_id,invite,
                 (datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()))
        bot=FakeBot()
        bot.fail_revoke=True
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"skipped_inactive_subscription_revoke_failed")
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status,last_error FROM vip_membership_actions").fetchone()
            member=conn.execute("SELECT status,last_error FROM vip_memberships WHERE telegram_id=7001").fetchone()
        self.assertEqual(action["status"],"uncertain")
        self.assertIn("manual review",action["last_error"])
        self.assertEqual(member["status"],"manual_review")
        self.assertIn("manual review",member["last_error"])
        visible=vip_membership.list_uncertain_invite_actions(9001,db_path=self.db)
        self.assertEqual([item["id"] for item in visible],[1])

    def test_owner_retry_replaces_expired_vip_invite_before_sending(self):
        old_link="https://t.me/+EXPIRED_OLD_LINK"
        past=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()
        with admin_database.connect(self.db) as conn:
            conn.execute("""UPDATE vip_membership_actions SET status='retryable',
                invite_link=?,invite_expires_at_utc=?,available_at_utc=?
                WHERE action_type='create_invite'""",
                (old_link,past,datetime.now(timezone.utc).isoformat()))
            conn.execute("""INSERT INTO vip_memberships(
                telegram_id,subscription_id,invite_link,invite_expires_at_utc,status
            ) VALUES(7001,?,?,?,'pending_invite')""",
                (self.subscription_id,old_link,past))
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"invite_sent")
        self.assertEqual([name for name,_ in bot.calls],["create","send"])
        self.assertNotIn(old_link,bot.calls[-1][1]["text"])
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status,invite_link,invite_expires_at_utc FROM vip_membership_actions").fetchone()
            member=conn.execute("SELECT invite_link,status FROM vip_memberships WHERE telegram_id=7001").fetchone()
        self.assertEqual(action["status"],"done")
        self.assertEqual(action["invite_link"],"https://t.me/+ONE_TIME_TEST_LINK")
        self.assertGreater(datetime.fromisoformat(action["invite_expires_at_utc"]),datetime.now(timezone.utc))
        self.assertEqual(member["invite_link"],"https://t.me/+ONE_TIME_TEST_LINK")
        self.assertEqual(member["status"],"pending_invite")

    def test_owner_retry_with_unknown_vip_invite_expiry_is_quarantined(self):
        old_link="https://t.me/+UNKNOWN_EXPIRY_LINK"
        with admin_database.connect(self.db) as conn:
            conn.execute("""UPDATE vip_membership_actions SET status='retryable',
                invite_link=?,invite_expires_at_utc=NULL,available_at_utc=?
                WHERE action_type='create_invite'""",
                (old_link,datetime.now(timezone.utc).isoformat()))
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"uncertain")
        self.assertEqual(bot.calls,[])
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status,invite_link FROM vip_membership_actions").fetchone()
        self.assertEqual(action["status"],"uncertain")
        self.assertEqual(action["invite_link"],old_link)

    def test_future_subscription_invite_is_deferred_until_start(self):
        future=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()
        with admin_database.connect(self.db) as conn:
            conn.execute("UPDATE subscriptions SET starts_at_utc=? WHERE id=?",(future,self.subscription_id))
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"scheduled")
        self.assertEqual(bot.calls,[])
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status,available_at_utc FROM vip_membership_actions").fetchone()
        self.assertEqual(action["status"],"retryable")
        self.assertEqual(action["available_at_utc"],future)

    def test_removal_is_skipped_when_successor_subscription_is_active(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("UPDATE vip_membership_actions SET status='done' WHERE action_type='create_invite'")
            conn.execute("""INSERT INTO subscriptions(telegram_id,package_code,starts_at_utc,ends_at_utc,status)
                VALUES(7001,'monthly',?,?,'active')""",
                ((datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),
                 (datetime.now(timezone.utc)+timedelta(days=60)).isoformat()))
            successor=conn.execute("SELECT MAX(id) AS id FROM subscriptions WHERE telegram_id=7001").fetchone()["id"]
            conn.execute("INSERT INTO vip_memberships(telegram_id,subscription_id,status) VALUES(7001,?,'joined')",
                (self.subscription_id,))
            conn.execute("""INSERT INTO vip_membership_actions(
                action_key,subscription_id,telegram_id,action_type,status,available_at_utc
                ) VALUES(?,?,?,'remove_member','pending',?)""",
                (f"vip:{self.subscription_id}:remove_member",self.subscription_id,7001,
                 datetime.now(timezone.utc).isoformat()))
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"skipped_active_subscription")
        self.assertEqual(bot.calls,[])
        with admin_database.connect(self.db) as conn:
            member=conn.execute("SELECT status,subscription_id FROM vip_memberships WHERE telegram_id=7001").fetchone()
            action=conn.execute("SELECT status FROM vip_membership_actions WHERE action_type='remove_member'").fetchone()
        self.assertEqual(member["status"],"joined")
        self.assertEqual(member["subscription_id"],successor)
        self.assertEqual(action["status"],"done")

    def test_invite_is_join_request_and_is_sent_privately(self):
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"invite_sent")
        self.assertEqual([c[0] for c in bot.calls],["create","send"])
        self.assertTrue(bot.calls[0][1]["creates_join_request"])
        with admin_database.connect(self.db) as conn:
            member=conn.execute("SELECT status,invite_link FROM vip_memberships WHERE telegram_id=7001").fetchone()
            action=conn.execute("SELECT status FROM vip_membership_actions").fetchone()
        self.assertEqual(member["status"],"pending_invite")
        self.assertEqual(action["status"],"done")

    def test_failed_private_delivery_retries_same_link_not_create_new_one(self):
        bot=FakeBot(); bot.fail_send=True
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"retryable")
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status,invite_link FROM vip_membership_actions").fetchone()
            conn.execute("UPDATE vip_membership_actions SET available_at_utc=?",(datetime.now(timezone.utc).isoformat(),))
        self.assertEqual(action["status"],"retryable")
        self.assertTrue(action["invite_link"])
        bot.fail_send=False
        retry=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(retry["outcome"],"invite_sent")
        self.assertEqual(sum(1 for name,_ in bot.calls if name=="create"),1)


    def test_ambiguous_private_invite_delivery_is_not_automatically_retried(self):
        bot=FakeBot()
        bot.fail_after_accept=True
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"uncertain")
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status,invite_link FROM vip_membership_actions").fetchone()
        self.assertEqual(action["status"],"uncertain")
        self.assertTrue(action["invite_link"])
        self.assertIsNone(vip_membership.claim_next_action(db_path=self.db))
        self.assertEqual(sum(1 for name,_ in bot.calls if name=="send"),1)

    def test_only_intended_active_user_is_approved(self):
        bot=FakeBot()
        asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        invite="https://t.me/+ONE_TIME_TEST_LINK"
        with admin_database.connect(self.db) as conn:
            saved=conn.execute("SELECT * FROM vip_memberships WHERE telegram_id=7001").fetchone()
        self.assertEqual(saved["invite_link"],invite)
        self.assertEqual(saved["status"],"pending_invite")
        good=SimpleNamespace(chat_join_request=SimpleNamespace(
            chat=SimpleNamespace(id=int(vip_membership._channel_id())),
            from_user=SimpleNamespace(id=7001),
            invite_link=SimpleNamespace(invite_link=invite)))
        context=SimpleNamespace(bot=bot)
        self.assertTrue(asyncio.run(vip_membership.handle_chat_join_request(good,context,db_path=self.db)))
        wrong=SimpleNamespace(chat_join_request=SimpleNamespace(
            chat=SimpleNamespace(id=int(vip_membership._channel_id())),
            from_user=SimpleNamespace(id=7002),
            invite_link=SimpleNamespace(invite_link=invite)))
        self.assertFalse(asyncio.run(vip_membership.handle_chat_join_request(wrong,context,db_path=self.db)))
        names=[name for name,_ in bot.calls]
        self.assertIn("approve",names); self.assertIn("decline",names); self.assertIn("revoke",names)

    def test_cancellation_during_join_approval_queues_post_approval_removal(self):
        invite="https://t.me/+RACE_TEST_LINK"
        with admin_database.connect(self.db) as conn:
            conn.execute("""INSERT INTO vip_memberships(
                telegram_id,subscription_id,invite_link,invite_expires_at_utc,status
            ) VALUES(7001,?,?,?,'pending_invite')""",
                (self.subscription_id,invite,
                 (datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()))
        class CancellingApprovalBot(FakeBot):
            async def approve_chat_join_request(inner,**kwargs):
                await super(CancellingApprovalBot,inner).approve_chat_join_request(**kwargs)
                with admin_database.connect(self.db) as conn:
                    conn.execute("UPDATE subscriptions SET status='cancelled' WHERE id=?",
                        (self.subscription_id,))
                    conn.execute("""INSERT OR IGNORE INTO vip_membership_actions(
                        action_key,subscription_id,telegram_id,action_type,status,available_at_utc
                    ) VALUES(?,?,?,'remove_member','pending',?)""",
                        (f"vip:{self.subscription_id}:cancel_remove_member",
                         self.subscription_id,7001,datetime.now(timezone.utc).isoformat()))
        bot=CancellingApprovalBot()
        update=SimpleNamespace(chat_join_request=SimpleNamespace(
            chat=SimpleNamespace(id=int(vip_membership._channel_id())),
            from_user=SimpleNamespace(id=7001),
            invite_link=SimpleNamespace(invite_link=invite)))
        context=SimpleNamespace(bot=bot)
        accepted=asyncio.run(vip_membership.handle_chat_join_request(
            update,context,db_path=self.db))
        self.assertFalse(accepted)
        with admin_database.connect(self.db) as conn:
            member=conn.execute("SELECT status FROM vip_memberships WHERE telegram_id=7001").fetchone()
            removals=conn.execute("""SELECT COUNT(*) AS total FROM vip_membership_actions
                WHERE telegram_id=7001 AND action_type='remove_member'
                  AND status IN ('pending','sending','retryable')""").fetchone()["total"]
        self.assertEqual(member["status"],"manual_review")
        self.assertEqual(removals,1)
        self.assertIn("approve",[name for name,_ in bot.calls])
        self.assertIn("revoke",[name for name,_ in bot.calls])

    def test_expiry_removal_bans_then_unbans(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO vip_memberships(telegram_id,subscription_id,status) VALUES(7001,?,'joined')",(self.subscription_id,))
            conn.execute("UPDATE subscriptions SET ends_at_utc=? WHERE id=?",
                ((datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),self.subscription_id))
        self.assertEqual(admin_panel.expire_subscriptions(db_path=self.db),1)
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"removed")
        self.assertEqual([c[0] for c in bot.calls],["ban","unban"])
        with admin_database.connect(self.db) as conn:
            status=conn.execute("SELECT status FROM vip_memberships WHERE telegram_id=7001").fetchone()["status"]
        self.assertEqual(status,"removed")


    def test_subscription_cancelled_during_invite_creation_revokes_link(self):
        class CancellingBot(FakeBot):
            def __init__(self, db_path):
                super().__init__()
                self.db_path=db_path
            async def create_chat_invite_link(self, **kwargs):
                result=await super().create_chat_invite_link(**kwargs)
                with admin_database.connect(self.db_path) as conn:
                    conn.execute("UPDATE subscriptions SET status='cancelled' WHERE id=?",
                        (self.subscription_id,))
                return result

        bot=CancellingBot(self.db)
        bot.subscription_id=self.subscription_id
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"skipped_inactive_subscription")
        self.assertEqual([name for name,_ in bot.calls],["create","revoke"])
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status FROM vip_membership_actions").fetchone()
            member=conn.execute("SELECT 1 FROM vip_memberships WHERE telegram_id=7001").fetchone()
        self.assertEqual(action["status"],"done")
        self.assertIsNone(member)

    def test_renewal_during_removal_queues_reinvite(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO vip_memberships(telegram_id,subscription_id,status) VALUES(7001,?,'joined')",
                (self.subscription_id,))
            conn.execute("UPDATE subscriptions SET ends_at_utc=? WHERE id=?",
                ((datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),self.subscription_id))
        self.assertEqual(admin_panel.expire_subscriptions(db_path=self.db),1)

        class RenewingBot(FakeBot):
            def __init__(self, db_path):
                super().__init__()
                self.db_path=db_path
                self.renewed=False
            async def ban_chat_member(self, **kwargs):
                await super().ban_chat_member(**kwargs)
                if not self.renewed:
                    self.renewed=True
                    with admin_database.connect(self.db_path) as conn:
                        now=datetime.now(timezone.utc)
                        conn.execute("""INSERT INTO subscriptions(
                            telegram_id,package_code,starts_at_utc,ends_at_utc,status
                        ) VALUES(7001,'monthly',?,?,'active')""",
                            (now.isoformat(),(now+timedelta(days=30)).isoformat()))

        bot=RenewingBot(self.db)
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"reinvite_queued_after_race")
        with admin_database.connect(self.db) as conn:
            queued=conn.execute("""SELECT status FROM vip_membership_actions
                WHERE action_type='create_invite' ORDER BY id DESC LIMIT 1""").fetchone()
            member=conn.execute("SELECT status FROM vip_memberships WHERE telegram_id=7001").fetchone()
        self.assertEqual(queued["status"],"pending")
        self.assertEqual(member["status"],"removed")


    def test_owner_block_revokes_vip_and_unblock_does_not_restore_access(self):
        invite="https://t.me/+BLOCKED_ACCOUNT_LINK"
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO vip_memberships(telegram_id,subscription_id,invite_link,status) VALUES(7001,?,?,'joined')",
                (self.subscription_id,invite))
            conn.execute("UPDATE vip_membership_actions SET invite_link=? WHERE action_type='create_invite'",(invite,))
        admin_panel.set_user_blocked(9001,7001,True)
        with admin_database.connect(self.db) as conn:
            blocked=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=7001").fetchone()["is_blocked"]
            invite_action=conn.execute("SELECT status FROM vip_membership_actions WHERE action_type='create_invite'").fetchone()["status"]
            removal=conn.execute("SELECT status FROM vip_membership_actions WHERE action_type='remove_member'").fetchone()
        self.assertEqual(blocked,1)
        self.assertEqual(invite_action,"done")
        self.assertIsNotNone(removal)
        self.assertEqual(removal["status"],"pending")
        # Clearing the flag before the worker runs must not silently undo the
        # already-queued owner suspension or restore VIP access.
        admin_panel.set_user_blocked(9001,7001,False)
        bot=FakeBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"removed_blocked_account")
        self.assertEqual([name for name,_ in bot.calls],["revoke","ban","unban"])
        with admin_database.connect(self.db) as conn:
            member=conn.execute("SELECT status FROM vip_memberships WHERE telegram_id=7001").fetchone()
            pending_invites=conn.execute("SELECT COUNT(*) AS total FROM vip_membership_actions WHERE action_type='create_invite' AND status IN ('pending','retryable')").fetchone()["total"]
        self.assertEqual(member["status"],"removed")
        self.assertEqual(pending_invites,0)
        with admin_database.connect(self.db) as conn:
            blocked_after=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=7001").fetchone()["is_blocked"]
        self.assertEqual(blocked_after,0)

    def test_block_during_invite_creation_revokes_link_and_never_sends_it(self):
        class BlockingCreateBot(FakeBot):
            async def create_chat_invite_link(inner,**kwargs):
                result=await super(BlockingCreateBot,inner).create_chat_invite_link(**kwargs)
                admin_panel.set_user_blocked(9001,7001,True)
                return result
        bot=BlockingCreateBot()
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"skipped_blocked_account")
        self.assertEqual([name for name,_ in bot.calls],["create","revoke"])
        with admin_database.connect(self.db) as conn:
            action=conn.execute("SELECT status FROM vip_membership_actions WHERE action_type='create_invite'").fetchone()
            self.assertEqual(action["status"],"done")

    def test_blocked_user_join_request_is_declined(self):
        invite="https://t.me/+BLOCKED_JOIN_LINK"
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO vip_memberships(telegram_id,subscription_id,invite_link,invite_expires_at_utc,status) VALUES(7001,?,?,?,'pending_invite')",
                (self.subscription_id,invite,(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()))
            conn.execute("UPDATE users SET is_blocked=1 WHERE telegram_id=7001")
        update=SimpleNamespace(chat_join_request=SimpleNamespace(
            chat=SimpleNamespace(id=int(vip_membership._channel_id())),
            from_user=SimpleNamespace(id=7001),
            invite_link=SimpleNamespace(invite_link=invite)))
        bot=FakeBot()
        accepted=asyncio.run(vip_membership.handle_chat_join_request(
            update,SimpleNamespace(bot=bot),db_path=self.db))
        self.assertFalse(accepted)
        self.assertEqual([name for name,_ in bot.calls],["decline"])

    def test_block_during_join_approval_queues_removal_even_with_active_subscription(self):
        invite="https://t.me/+BLOCK_DURING_APPROVAL"
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO vip_memberships(telegram_id,subscription_id,invite_link,invite_expires_at_utc,status) VALUES(7001,?,?,?,'pending_invite')",
                (self.subscription_id,invite,(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()))
        class BlockingApprovalBot(FakeBot):
            async def approve_chat_join_request(inner,**kwargs):
                await super(BlockingApprovalBot,inner).approve_chat_join_request(**kwargs)
                with admin_database.connect(self.db) as conn:
                    conn.execute("UPDATE users SET is_blocked=1 WHERE telegram_id=7001")
        update=SimpleNamespace(chat_join_request=SimpleNamespace(
            chat=SimpleNamespace(id=int(vip_membership._channel_id())),
            from_user=SimpleNamespace(id=7001),
            invite_link=SimpleNamespace(invite_link=invite)))
        bot=BlockingApprovalBot()
        accepted=asyncio.run(vip_membership.handle_chat_join_request(
            update,SimpleNamespace(bot=bot),db_path=self.db))
        self.assertFalse(accepted)
        with admin_database.connect(self.db) as conn:
            member=conn.execute("SELECT status FROM vip_memberships WHERE telegram_id=7001").fetchone()
            removal=conn.execute("SELECT status FROM vip_membership_actions WHERE action_type='remove_member'").fetchone()
        self.assertEqual(member["status"],"manual_review")
        self.assertIsNotNone(removal)
        self.assertEqual(removal["status"],"pending")
        self.assertIn("revoke",[name for name,_ in bot.calls])

    def _make_uncertain_invite(self, *, with_link=True):
        now=datetime.now(timezone.utc)
        with admin_database.connect(self.db) as conn:
            conn.execute("""UPDATE vip_membership_actions SET status='uncertain',
                invite_link=?,invite_expires_at_utc=?,last_error='client response lost'
                WHERE action_type='create_invite'""",
                ("https://t.me/+ONE_TIME_TEST_LINK" if with_link else None,
                 (now+timedelta(hours=2)).isoformat() if with_link else None))
        return 1

    def test_owner_can_confirm_uncertain_invite_was_delivered(self):
        self._make_uncertain_invite()
        rows=vip_membership.list_uncertain_invite_actions(9001,db_path=self.db)
        self.assertEqual(len(rows),1)
        result=vip_membership.reconcile_uncertain_invite(
            9001,1,"delivered","Checked the customer's Telegram chat",db_path=self.db)
        self.assertEqual(result["status"],"done")
        with admin_database.connect(self.db) as conn:
            log=conn.execute("SELECT action,details FROM admin_logs WHERE target_id='1'").fetchone()
        self.assertEqual(log["action"],"vip_invite_delivery_reconciled")
        details=__import__("json").loads(log["details"])
        self.assertNotIn("telegram_id",details)
        self.assertNotIn("reason",details)
        self.assertTrue(details["reason_recorded"])

    def test_owner_can_authorize_retry_only_after_manual_confirmation(self):
        self._make_uncertain_invite()
        result=vip_membership.reconcile_uncertain_invite(
            9001,1,"retry","Confirmed the customer did not receive the message",db_path=self.db)
        self.assertEqual(result["status"],"retryable")
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT last_error FROM vip_membership_actions WHERE id=1").fetchone()
            audit=conn.execute("SELECT details FROM admin_logs WHERE target_id='1'").fetchone()
        self.assertEqual(row["last_error"],"Owner authorized retry after manual inspection")
        self.assertNotIn("Confirmed the customer",audit["details"])
        claimed=vip_membership.claim_next_action(db_path=self.db)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["invite_link"],"https://t.me/+ONE_TIME_TEST_LINK")

    def test_uncertain_invite_without_known_link_requires_manual_review(self):
        self._make_uncertain_invite(with_link=False)
        with self.assertRaisesRegex(ValueError,"creation itself is uncertain"):
            vip_membership.reconcile_uncertain_invite(
                9001,1,"retry","Checked chat",db_path=self.db)

    def test_non_owner_cannot_reconcile_uncertain_invites(self):
        self._make_uncertain_invite()
        with self.assertRaises(PermissionError):
            vip_membership.reconcile_uncertain_invite(
                7001,1,"delivered","Not authorized",db_path=self.db)



    def test_membership_delivery_persistence_redacts_untrusted_error_text(self):
        claimed=vip_membership.claim_next_action(db_path=self.db)
        self.assertIsNotNone(claimed)
        sensitive="Authorization: Bearer TEST_SECRET echoed provider response"
        self.assertTrue(vip_membership._mark_uncertain(
            claimed,sensitive,db_path=self.db))
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT last_error FROM vip_membership_actions WHERE id=?",
                (claimed["id"],)).fetchone()
        self.assertNotIn("TEST_SECRET",row["last_error"])
        self.assertNotIn("Authorization",row["last_error"])
        self.assertEqual(row["last_error"],
            "Telegram membership operation failed; inspect protected operational logs")


    def test_cancel_during_invite_creation_keeps_link_uncertain_if_revoke_fails(self):
        class CancellingAndFailingRevokeBot(FakeBot):
            def __init__(inner, db_path):
                super().__init__()
                inner.db_path=db_path
                inner.subscription_id=self.subscription_id
                inner.fail_revoke=True
            async def create_chat_invite_link(inner, **kwargs):
                result=await super().create_chat_invite_link(**kwargs)
                with admin_database.connect(inner.db_path) as conn:
                    conn.execute("UPDATE subscriptions SET status='cancelled' WHERE id=?",
                        (inner.subscription_id,))
                return result

        bot=CancellingAndFailingRevokeBot(self.db)
        result=asyncio.run(vip_membership.process_next_action(bot,db_path=self.db))
        self.assertEqual(result["outcome"],"revocation_requires_manual_review")
        self.assertEqual([name for name,_ in bot.calls],["create","revoke"])
        with admin_database.connect(self.db) as conn:
            action=conn.execute("""SELECT status,invite_link,invite_expires_at_utc
                FROM vip_membership_actions WHERE action_type='create_invite'""").fetchone()
        self.assertEqual(action["status"],"uncertain")
        self.assertEqual(action["invite_link"],"https://t.me/+ONE_TIME_TEST_LINK")
        self.assertIsNotNone(action["invite_expires_at_utc"])
        visible=vip_membership.list_uncertain_invite_actions(9001,db_path=self.db)
        self.assertEqual([item["id"] for item in visible],[1])


if __name__=="__main__":
    unittest.main()
