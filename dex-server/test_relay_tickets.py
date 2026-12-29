#!/usr/bin/env python3
"""Exercise the internal Relay ticket API logic against a temporary SQLite DB."""
import tempfile
import unittest
from pathlib import Path
import access_manager as am

class TicketTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db = am.DB
        am.DB = str(Path(self.temp.name) / "test.sqlite3")
        am.init()
        self.c = am.db()
        self.c.execute("INSERT INTO computers(id,name,first_seen,last_seen) VALUES('target','Target',1,1)")
        self.c.execute("INSERT INTO computers(id,name,first_seen,last_seen) VALUES('initiator','Source',1,1)")
        self.c.commit()
        self.c.execute("BEGIN IMMEDIATE")

    def tearDown(self):
        self.c.close()
        am.DB = self.old_db
        self.temp.cleanup()

    def issue(self, session="session"):
        return am.issue_relay_ticket(self.c, session, "initiator", "target", now=100)

    def test_two_distinct_single_use_legs(self):
        status, ticket = self.issue()
        self.assertEqual(status, 200)
        self.assertNotEqual(ticket["initiator_ticket"], ticket["target_ticket"])
        for role in ("initiator","target"):
            args=("session",role,ticket[role+"_ticket"])
            self.assertEqual(am.consume_relay_ticket(self.c,*args,now=101)[0],200)
            self.assertEqual(am.consume_relay_ticket(self.c,*args,now=101)[0],403)
        self.assertEqual(self.issue()[0],409)

    def test_wrong_role_session_and_expiry(self):
        _, ticket = self.issue()
        token=ticket["initiator_ticket"]
        self.assertEqual(am.consume_relay_ticket(self.c,"session","target",token,now=101)[0],403)
        self.assertEqual(am.consume_relay_ticket(self.c,"other","initiator",token,now=101)[0],403)
        self.assertEqual(am.consume_relay_ticket(self.c,"session","initiator",token,now=160)[0],403)

    def test_target_revoked_after_issue(self):
        _, ticket = self.issue()
        self.c.execute("UPDATE computers SET revoked=1 WHERE id='target'")
        self.assertEqual(am.consume_relay_ticket(self.c,"session","target",ticket["target_ticket"],now=101)[0],403)

    def test_policy_denies_ungranted_initiator(self):
        self.c.execute("UPDATE settings SET v='1' WHERE k='require_relay_key'")
        self.assertEqual(self.issue()[0],403)

    def test_unknown_and_self(self):
        for source in ("unknown", "target"):
            self.assertEqual(am.issue_relay_ticket(self.c,"s",source,"target")[0],403)

    def test_revoke_between_legs(self):
        _, ticket = self.issue()
        self.assertEqual(am.consume_relay_ticket(self.c,"session","target",ticket["target_ticket"],101)[0],200)
        self.c.execute("UPDATE computers SET revoked=1 WHERE id='initiator'")
        self.assertEqual(am.consume_relay_ticket(self.c,"session","initiator",ticket["initiator_ticket"],102)[0],403)

    def test_capacity_recovers_at_expiry(self):
        self.addCleanup(setattr, am, "MAX_RELAY_TICKETS", am.MAX_RELAY_TICKETS)
        am.MAX_RELAY_TICKETS = 1
        self.assertEqual(self.issue()[0],200)
        self.assertEqual(self.issue("next")[0],503)
        self.assertEqual(am.issue_relay_ticket(self.c,"next","initiator","target",160)[0],200)

    def test_replay_after_reopen(self):
        _, ticket = self.issue()
        args = ("session", "initiator", ticket["initiator_ticket"])
        self.assertEqual(am.consume_relay_ticket(self.c, *args, now=101)[0], 200)
        self.c.commit()
        self.c.close()
        self.c = am.db()
        self.c.execute("BEGIN IMMEDIATE")
        self.assertEqual(am.consume_relay_ticket(self.c, *args, now=102)[0], 403)

    def binding(self):
        import base64
        body = {"session_id": "pair", "initiator": "initiator", "target": "target",
                "initiator_pk": base64.b64encode(bytes(range(32))).decode(),
                "target_pk": base64.b64encode(bytes(range(1,33))).decode()}
        self.assertEqual(am.bind_relay(self.c, body)[0], 200)
        request = {"session_id":"pair", "role":"initiator", "id":"initiator"}
        status, reply = am.relay_leg(self.c, request)
        self.assertEqual(status, 200)
        self.assertEqual(reply["pk"], body["initiator_pk"])
        request["generation"] = reply["generation"]
        return request

    def test_role_generation_and_revocation(self):
        request = self.binding()
        for change in ({"role":"target"}, {"id":""}, {"generation":"expired"}, {"session_id":"wrong"}):
            self.assertEqual(am.relay_leg(self.c, request | change, True)[0], 403)
        self.c.execute("UPDATE computers SET revoked=1 WHERE id='target'")
        self.assertEqual(am.relay_leg(self.c, request, True)[0], 403)

    def test_unbound_and_expired(self):
        am.issue_relay_ticket(self.c, "old", "initiator", "target")
        request = self.binding()
        self.assertEqual(am.relay_leg(self.c, request | {"session_id":"old"})[0], 403)
        self.c.execute("UPDATE relay_tickets SET expires=0")
        self.assertEqual(am.relay_leg(self.c, request, True)[0], 403)

    def test_concurrent_consume(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import closing
        request = self.binding()
        self.c.commit()

        def consume(_):
            with closing(am.db()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                return am.relay_leg(connection, request, True)[0]

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(consume, range(2))), [200, 403])

    def test_only_hashes_are_stored(self):
        _, ticket=self.issue()
        row=self.c.execute("SELECT * FROM relay_tickets").fetchone()
        self.assertNotIn(ticket["initiator_ticket"],tuple(row))
        self.assertNotIn(ticket["target_ticket"],tuple(row))

if __name__=="__main__":
    unittest.main()
