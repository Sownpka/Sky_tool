"""Tests for free license codes (license_db.create_code / activate / revoke_code, admin.py CLI, HTTP 409, i18n).

Run from sky_tool/server:   python -m pytest tests -q
Temp DBs only.
"""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))
sys.path.insert(0, str(SERVER.parent))

from license_db import LicenseDB, LicenseError, normalize_code  # noqa: E402

try:
    import license_server  # noqa: E402
except Exception:  # cryptography missing
    license_server = None

DEV1 = "a" * 32
DEV2 = "b" * 32
CODE_RE = re.compile(r"^SKY-[A-Z0-9]{5}-[A-Z0-9]{5}-[A-Z0-9]{5}-[A-Z0-9]{5}$")

OLD_SCHEMA = """
CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  pw_hash TEXT NOT NULL, created_at INTEGER NOT NULL, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE licenses (
  id INTEGER PRIMARY KEY, code_hash TEXT NOT NULL UNIQUE, code_hint TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  device_id TEXT, status TEXT NOT NULL DEFAULT 'active', note TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL, activated_at INTEGER, revoked_at INTEGER);
CREATE INDEX idx_licenses_user ON licenses(user_id, status);
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "licenses.db"
        self.db = LicenseDB(self.path)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.db.close)

    def user(self, name):
        self.db.register(name, "secret123")
        return self.db.find_user(name)["id"]

    def row(self, cid):
        return self.db._conn.execute("SELECT * FROM licenses WHERE id = ?", (cid,)).fetchone()


class MigrationTests(unittest.TestCase):
    def make_old(self, path):
        c = sqlite3.connect(str(path))
        c.executescript(OLD_SCHEMA)
        c.execute("INSERT INTO users VALUES (1,'alice','x',1,0)")
        c.execute("INSERT INTO users VALUES (2,'bob','x',2,0)")
        c.execute("INSERT INTO licenses VALUES (1,'h1','AAAA',1,?, 'active','n1',10,11,NULL)", (DEV1,))
        c.execute("INSERT INTO licenses VALUES (2,'h2','BBBB',2,NULL,'revoked','n2',12,NULL,13)")
        c.commit()
        c.close()

    def test_migrate_keeps_rows_nullable_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "licenses.db"
            self.make_old(p)
            db = LicenseDB(p)
            c = db._conn
            col = next(r for r in c.execute("PRAGMA table_info(licenses)") if r["name"] == "user_id")
            self.assertEqual(col["notnull"], 0)
            rows = [tuple(r) for r in c.execute("SELECT * FROM licenses ORDER BY id")]
            self.assertEqual(rows, [(1, "h1", "AAAA", 1, DEV1, "active", "n1", 10, 11, None),
                                    (2, "h2", "BBBB", 2, None, "revoked", "n2", 12, None, 13)])
            idx = {r["name"] for r in c.execute("PRAGMA index_list(licenses)")}
            self.assertIn("idx_licenses_user", idx)
            uniq = [r for r in c.execute("PRAGMA index_list(licenses)") if r["unique"]]
            cols = [[i["name"] for i in c.execute(f"PRAGMA index_info({u['name']})")] for u in uniq]
            self.assertIn(["code_hash"], cols)
            fks = list(c.execute("PRAGMA foreign_key_list(licenses)"))
            self.assertEqual([(f["table"], f["from"]) for f in fks], [("users", "user_id")])
            self.assertEqual(c.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='licenses_old'").fetchone())
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("INSERT INTO licenses (code_hash, code_hint, created_at) VALUES ('h1','x',1)")
            self.assertTrue(db.create_code("x"))  # NULL user_id now allowed
            before = [tuple(r) for r in c.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name")]
            db.close()
            db2 = LicenseDB(p)  # second run: no-op
            after = [tuple(r) for r in db2._conn.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name")]
            self.assertEqual(before, after)
            self.assertEqual(db2._conn.execute("SELECT COUNT(*) FROM licenses").fetchone()[0], 3)
            db2.close()

    def test_fresh_db_is_nullable(self):
        with tempfile.TemporaryDirectory() as d:
            db = LicenseDB(Path(d) / "x.db")
            db.close()
            db = LicenseDB(Path(d) / "x.db")
            col = next(r for r in db._conn.execute("PRAGMA table_info(licenses)") if r["name"] == "user_id")
            self.assertEqual(col["notnull"], 0)
            db.close()


class CreateCodeTests(Base):
    def test_create_code(self):
        cid, code, hint, created = self.db.create_code("promo")
        self.assertRegex(code, CODE_RE)
        self.assertEqual(hint, code[-4:])
        self.assertIsInstance(created, int)
        r = self.row(cid)
        self.assertIsNone(r["user_id"])
        self.assertIsNone(r["device_id"])
        self.assertEqual(r["status"], "active")
        self.assertEqual(r["note"], "promo")
        self.assertEqual(r["code_hint"], hint)
        norm = code.replace("-", "")
        self.assertEqual(r["code_hash"], hashlib.sha256(normalize_code(code).encode()).hexdigest())
        dump = json.dumps([list(map(str, x)) for x in self.db._conn.execute("SELECT * FROM licenses")])
        self.assertNotIn(code, dump)
        self.assertNotIn(norm, dump)

    def test_codes_unique(self):
        self.assertEqual(len({self.db.create_code()[1] for _ in range(20)}), 20)


class ActivateTests(Base):
    def err(self, *a):
        with self.assertRaises(LicenseError) as cm:
            self.db.activate(*a)
        return cm.exception

    def test_bind(self):
        uid = self.user("alice")
        cid, code, _, _ = self.db.create_code()
        self.db.activate(uid, code, DEV1)
        r = self.row(cid)
        self.assertEqual((r["user_id"], r["device_id"], r["status"]), (uid, DEV1, "active"))
        self.assertIsNotNone(r["activated_at"])
        self.assertTrue(self.db.is_licensed(uid, DEV1))
        self.db.activate(uid, code, DEV1)  # same device again is fine

    def test_lowercase_spaced_code(self):
        uid = self.user("alice")
        cid, code, _, _ = self.db.create_code()
        self.db.activate(uid, code.lower().replace("-", " "), DEV1)
        self.assertEqual(self.row(cid)["user_id"], uid)

    def test_other_account(self):
        a, b = self.user("alice"), self.user("bobby")
        _, code, _, _ = self.db.create_code()
        self.db.activate(a, code, DEV1)
        self.assertEqual(self.err(b, code, DEV1).code, "code_other_account")
        self.assertEqual(self.err(b, code, DEV2).code, "code_other_account")

    def test_other_device(self):
        a = self.user("alice")
        _, code, _, _ = self.db.create_code()
        self.db.activate(a, code, DEV1)
        self.assertEqual(self.err(a, code, DEV2).code, "code_other_device")

    def test_revoked_unused(self):
        a = self.user("alice")
        cid, code, _, _ = self.db.create_code()
        self.db.revoke_code(cid)
        self.assertEqual(self.err(a, code, DEV1).code, "code_revoked")
        self.assertIsNone(self.row(cid)["user_id"])

    def test_revoked_after_claim(self):
        a = self.user("alice")
        cid, code, _, _ = self.db.create_code()
        self.db.activate(a, code, DEV1)
        self.db.revoke_code(cid)
        self.assertEqual(self.err(a, code, DEV1).code, "code_revoked")

    def test_account_has_license_keeps_code_unused(self):
        a = self.user("alice")
        _, c1, _, _ = self.db.create_code()
        cid2, c2, _, _ = self.db.create_code()
        self.db.activate(a, c1, DEV1)
        e = self.err(a, c2, DEV1)
        self.assertEqual((e.code, e.status), ("code_account_has_license", 409))
        r = self.row(cid2)
        self.assertIsNone(r["user_id"])
        self.assertIsNone(r["device_id"])
        self.assertIsNone(r["activated_at"])
        b = self.user("bobby")
        self.db.issue("bobby")  # admin-issued license also counts
        self.assertEqual(self.err(b, c2, DEV2).code, "code_account_has_license")
        self.assertIsNone(self.row(cid2)["user_id"])

    def test_after_revoke_account_can_take_free_code(self):
        a = self.user("alice")
        c1id, c1, _, _ = self.db.create_code()
        _, c2, _, _ = self.db.create_code()
        self.db.activate(a, c1, DEV1)
        self.db.revoke_code(c1id)
        self.db.activate(a, c2, DEV1)
        self.assertTrue(self.db.is_licensed(a, DEV1))

    def test_bad_inputs(self):
        a = self.user("alice")
        self.assertEqual(self.err(a, "SKY-AAAAA-AAAAA-AAAAA-AAAAA", DEV1).code, "bad_code")
        _, code, _, _ = self.db.create_code()
        self.assertEqual(self.err(a, code, "zz").code, "bad_device")
        self.assertEqual(self.err(a, "short", DEV1).code, "bad_code")


class ConcurrencyTests(Base):
    def test_separate_connections_one_wins(self):
        users = [self.user(f"user{i}") for i in range(6)]
        cid, code, _, _ = self.db.create_code()
        dbs = [LicenseDB(self.path) for _ in users]
        for d in dbs:
            self.addCleanup(d.close)
        barrier = threading.Barrier(len(users))
        results = []

        def go(d, uid, dev):
            barrier.wait()
            try:
                d.activate(uid, code, dev)
                results.append("ok")
            except LicenseError as e:
                results.append(e.code)
            except sqlite3.OperationalError as e:
                results.append("locked:" + str(e))

        ts = [threading.Thread(target=go, args=(d, u, f"{i:x}" * 32))
              for i, (d, u) in enumerate(zip(dbs, users), 1)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(results.count("ok"), 1, results)
        self.assertFalse([r for r in results if r.startswith("locked")], results)
        self.assertIn(self.row(cid)["user_id"], users)
        self.assertEqual(results.count("code_other_account"), len(users) - 1, results)

    def test_same_user_two_codes_one_wins(self):
        uid = self.user("alice")
        codes = [self.db.create_code()[1] for _ in range(2)]
        dbs = [LicenseDB(self.path) for _ in codes]
        for d in dbs:
            self.addCleanup(d.close)
        barrier = threading.Barrier(2)
        results = []

        def go(d, c):
            barrier.wait()
            try:
                d.activate(uid, c, DEV1)
                results.append("ok")
            except LicenseError as e:
                results.append(e.code)

        ts = [threading.Thread(target=go, args=(d, c)) for d, c in zip(dbs, codes)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(results), ["code_account_has_license", "ok"])


class NullUserJoinTests(Base):
    def test_everything_with_null_rows(self):
        a = self.user("alice")
        self.user("carol")
        for _ in range(3):
            self.db.create_code("free")
        nulls = lambda: self.db._conn.execute("SELECT COUNT(*) FROM licenses WHERE user_id IS NULL").fetchone()[0]
        self.assertEqual({r["username"] for r in self.db.list_users()}, {"alice", "carol"})
        self.db.issue("alice", "paid")
        self.db.issue("alice", "paid2")
        self.assertEqual(len(self.db.license_history("alice")), 2)
        self.assertEqual(self.db.license_history("carol"), [])
        self.assertEqual(self.db.revoke("alice"), 1)
        self.assertEqual(self.db.revoke("carol"), 0)
        self.assertIsNone(self.db.active_license(a))
        self.assertFalse(self.db.is_licensed(a, DEV1))
        # request/approve flow
        self.db.issue("alice")
        lic = self.db.active_license(a)
        self.db._conn.execute("UPDATE licenses SET device_id=?, activated_at=1 WHERE id=?", (DEV1, lic["id"]))
        self.db.request_device(a, DEV2, "new pc")
        self.assertEqual([r["username"] for r in self.db.pending_requests()], ["alice"])
        self.assertEqual(self.db.approve_request("alice"), DEV2)
        self.assertTrue(self.db.is_licensed(a, DEV2))
        # upgrades (carol has no license yet)
        c = self.db.find_user("carol")["id"]
        self.db.submit_upgrade(c, DEV1, "20260101-120000-0123456789ab.jpg", "pay")
        self.assertEqual([r["username"] for r in self.db.pending_upgrades()], ["carol"])
        self.assertEqual(self.db.approve_upgrade("carol"), DEV1)
        self.assertTrue(self.db.is_licensed(c, DEV1))
        # issue/revoke by username
        self.db.issue("carol")
        self.assertEqual(self.db.revoke("carol"), 1)
        self.assertEqual(self.db.license_history("carol")[-1]["status"], "revoked")
        tok = self.db.login("carol", "secret123")
        self.assertEqual(self.db.user_for_token(tok)["username"], "carol")
        self.assertEqual(nulls(), 3)  # unused codes untouched throughout


class AdminCliTests(unittest.TestCase):
    def setUp(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography not installed")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        LicenseDB(self.data / "licenses.db").close()
        self.env = dict(os.environ, SKY_LICENSE_DATA=str(self.data), PYTHONIOENCODING="utf-8")

    def run_admin(self, *args):
        return subprocess.run([sys.executable, str(SERVER / "admin.py"), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=self.env, cwd=str(SERVER))

    def count(self):
        c = sqlite3.connect(str(self.data / "licenses.db"))
        try:
            return c.execute("SELECT COUNT(*) FROM licenses").fetchone()[0]
        finally:
            c.close()

    def test_create_code_json(self):
        r = self.run_admin("create-code", "--note=hello", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, r.stdout)
        d = json.loads(lines[0])
        self.assertEqual(set(d), {"id", "code", "hint", "created_at"})
        self.assertRegex(d["code"], CODE_RE)
        self.assertEqual(d["hint"], d["code"][-4:])
        self.assertEqual(self.count(), 1)

    def test_create_code_no_note_and_spaced_note(self):
        self.assertEqual(self.run_admin("create-code", "--json").returncode, 0)
        r = self.run_admin("create-code", "--note", "with space note", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.count(), 2)

    def test_note_limits(self):
        r = self.run_admin("create-code", "--note=" + "x" * 100, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        for bad in ("x" * 101, "a\nb", "a\x07b", "a\x7fb", "tab\there"):
            r = self.run_admin("create-code", "--note=" + bad, "--json")
            self.assertEqual(r.returncode, 2, (repr(bad), r.stdout, r.stderr))
            self.assertEqual(r.stdout.strip(), "")
        self.assertEqual(self.count(), 1)

    def test_revoke_code_exit_codes(self):
        cid = json.loads(self.run_admin("create-code", "--json").stdout)["id"]
        self.assertEqual(self.run_admin("revoke-code", f"--id={cid}").returncode, 0)
        self.assertEqual(self.run_admin("revoke-code", f"--id={cid}").returncode, 4)
        self.assertEqual(self.run_admin("revoke-code", "--id=9999").returncode, 3)


@unittest.skipUnless(license_server, "license_server needs cryptography")
class HttpTests(Base):
    def test_409(self):
        app = license_server.App(self.db, None)
        srv = ThreadingHTTPServer(("127.0.0.1", 0),
                                  license_server.make_handler(app, license_server.RateLimiter(), False))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        tok = self.db.register("alice", "secret123")
        _, c1, _, _ = self.db.create_code()
        cid2, c2, _, _ = self.db.create_code()
        self.db.activate(self.db.find_user("alice")["id"], c1, DEV1)
        req = urllib.request.Request(
            f"http://127.0.0.1:{srv.server_address[1]}/api/activate", method="POST",
            data=json.dumps({"token": tok, "code": c2, "device_id": DEV1}).encode(),
            headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(cm.exception.code, 409)
        self.assertEqual(json.loads(cm.exception.read())["error"], "code_account_has_license")
        self.assertIsNone(self.row(cid2)["user_id"])


class I18nTests(unittest.TestCase):
    def test_texts(self):
        import i18n
        vi, en = i18n.STRINGS["lic_err_code_account_has_license"]
        self.assertTrue(vi.strip() and en.strip())
        self.assertNotEqual(vi, en)
        self.assertTrue(re.search(r"[À-ỹ]", vi))
        i18n._current = "vi"
        self.assertEqual(i18n.t("lic_err_code_account_has_license"), vi)
        i18n._current = "en"
        self.assertEqual(i18n.t("lic_err_code_account_has_license"), en)
        i18n._current = "vi"
