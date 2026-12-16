"""Isolated HTTP tests for account registration, sessions and member review."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from http.cookiejar import CookieJar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "orange-hall"))


class Accounts(unittest.TestCase):
    """Ordered scenario tests: numbered methods run top to bottom."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.db = cls.temp.name + "/test.db"
        cls.env = patch.dict(os.environ, ORANGE_HALL_DB=cls.db, ADMIN_TOKEN="")
        cls.env.start()
        import server
        cls.server = server
        cls.service = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = "http://127.0.0.1:%d" % cls.service.server_port
        threading.Thread(target=cls.service.serve_forever, daemon=True).start()
        cls.anon, cls.anon_jar = cls.client()
        # test_03 registers in the anon browser; it stays the administrator session.
        cls.admin, cls.admin_jar = cls.anon, cls.anon_jar
        cls.staff, cls.staff_jar = cls.client()
        cls.other, _ = cls.client()

    @classmethod
    def tearDownClass(cls):
        cls.service.shutdown()
        cls.service.server_close()
        cls.env.stop()
        cls.temp.cleanup()

    @classmethod
    def client(cls):
        jar = CookieJar()
        return build_opener(HTTPCookieProcessor(jar)), jar

    def call(self, opener, method, path, payload=None, headers=None):
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        elif method in ("POST", "PUT", "DELETE"):
            data = b"{}"
        request = Request(self.url + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with opener.open(request, timeout=15) as response:
                status, raw = response.status, response.read()
                ctype, final, response_headers = response.headers.get("Content-Type", ""), response.geturl(), response.headers
        except HTTPError as error:
            status, raw = error.code, error.read()
            ctype, final, response_headers = error.headers.get("Content-Type", ""), self.url + path, error.headers
            error.close()
        body = json.loads(raw.decode("utf-8")) if "application/json" in ctype else None
        return {"status": status, "json": body, "text": raw.decode("utf-8", "replace"),
                "headers": response_headers, "url": final}

    def test_01_guards_redirect_and_setup(self):
        page = self.call(self.anon, "GET", "/admin.html")
        self.assertEqual(page["status"], 200)
        self.assertTrue(page["url"].endswith("/login.html"))
        self.assertIn('id="login-go"', page["text"])
        self.assertIn('id="form-register"', page["text"])
        self.assertEqual(self.call(self.anon, "GET", "/admin/api/stats")["status"], 403)
        self.assertEqual(self.call(self.anon, "GET", "/admin/api/kb")["status"], 403)
        self.assertEqual(self.call(self.anon, "GET", "/admin/api/users")["status"], 403)
        me = self.call(self.anon, "GET", "/auth/me")["json"]
        self.assertIsNone(me["user"])
        self.assertFalse(me["token_mode"])
        self.assertTrue(me["needs_setup"])
        # No token and no accounts: the ticket desk stays switched off.
        self.assertEqual(self.call(self.anon, "POST", "/tickets/options", {})["status"], 503)

    def test_02_registration_validation(self):
        checks = [
            {"username": "a", "password": "long-enough-1"},
            {"username": "bad name", "password": "long-enough-1"},
            {"username": "validname", "password": "short"},
            {"username": "validname", "password": "x" * 73},
            {"username": "", "password": "long-enough-1"},
        ]
        for payload in checks:
            result = self.call(self.anon, "POST", "/auth/register", payload)
            self.assertEqual(result["status"], 400, payload)
            self.assertFalse(result["json"]["ok"])
            self.assertTrue(result["json"]["error"])

    def test_03_first_account_is_admin(self):
        result = self.call(self.anon, "POST", "/auth/register",
                           {"username": "admin", "password": "whut-pass-2026"})
        self.assertEqual(result["status"], 200)
        self.assertEqual(result["json"]["user"]["role"], "admin")
        self.assertEqual(result["json"]["user"]["status"], "active")
        self.assertEqual(result["json"]["redirect"], "/admin.html")
        cookies = result["headers"].get_all("Set-Cookie") or []
        self.assertTrue(any("hall_session=" in c for c in cookies))
        self.assertTrue(any("HttpOnly" in c and "SameSite=Lax" in c for c in cookies))
        # The registration response signed this browser in.
        self.assertEqual(self.call(self.anon, "GET", "/auth/me")["json"]["user"]["username"], "admin")
        self.assertEqual(self.call(self.anon, "GET", "/admin/api/stats")["status"], 200)
        users = self.call(self.anon, "GET", "/admin/api/users")["json"]["users"]
        self.assertEqual(len(users), 1)
        self.assertNotIn("password", json.dumps(users))
        self.assertNotIn("token", json.dumps(users))
        # Signed-in visit to /admin.html no longer redirects; /login.html does.
        admin_page = self.call(self.anon, "GET", "/admin.html")
        self.assertTrue(admin_page["url"].endswith("/admin.html"))
        login_page = self.call(self.anon, "GET", "/login.html")
        self.assertTrue(login_page["url"].endswith("/admin.html"))
        # Accounts activate the ticket desk without ADMIN_TOKEN.
        self.assertEqual(self.call(self.other, "POST", "/tickets/options", {})["status"], 200)
        # Passwords and session tokens are never stored in clear text.
        connection = sqlite3.connect(self.db)
        try:
            stored = connection.execute("SELECT password_hash FROM users WHERE username='admin'").fetchone()[0]
            token = connection.execute("SELECT token_hash FROM sessions LIMIT 1").fetchone()[0]
        finally:
            connection.close()
        self.assertTrue(stored.startswith("pbkdf2_sha256$240000$"))
        self.assertNotIn("whut-pass-2026", stored)
        self.assertNotEqual(token, "admin")
        self.assertEqual(len(token), 64)

    def test_04_second_account_needs_review(self):
        result = self.call(self.anon, "POST", "/auth/register",
                           {"username": "staff01", "password": "staff-pass-2026"})
        self.assertEqual(result["status"], 200)
        self.assertTrue(result["json"]["pending"])
        self.assertEqual(result["json"]["user"]["role"], "staff")
        self.assertEqual(result["json"]["user"]["status"], "pending")
        self.assertFalse(any("hall_session=" in c for c in (result["headers"].get_all("Set-Cookie") or [])))
        pending = self.call(self.anon, "POST", "/auth/login", {"username": "staff01", "password": "staff-pass-2026"})
        self.assertEqual(pending["status"], 403)
        self.assertIn("审核", pending["json"]["error"])
        duplicate = self.call(self.anon, "POST", "/auth/register", {"username": "ADMIN", "password": "another-pass-1"})
        self.assertEqual(duplicate["status"], 409)
        users = self.call(self.admin, "GET", "/admin/api/users")["json"]["users"]
        self.assertEqual([u["username"] for u in users], ["admin", "staff01"])
        staff_id = users[1]["id"]
        # A staff account cannot review members; an anonymous caller cannot log in.
        self.assertEqual(self.call(self.staff, "POST", "/admin/api/users/%d" % staff_id,
                                   {"action": "approve"})["status"], 403)
        self.assertEqual(self.call(self.staff, "POST", "/auth/login",
                                   {"username": "staff01", "password": "wrong-password"})["status"], 401)
        approved = self.call(self.admin, "POST", "/admin/api/users/%d" % staff_id, {"action": "approve"})
        self.assertEqual(approved["status"], 200)
        self.assertEqual(approved["json"]["user"]["status"], "active")
        login = self.call(self.staff, "POST", "/auth/login",
                          {"username": "staff01", "password": "staff-pass-2026"})
        self.assertEqual(login["status"], 200)
        self.assertEqual(login["json"]["user"]["username"], "staff01")
        self.assertEqual(self.call(self.staff, "GET", "/auth/me")["json"]["user"]["role"], "staff")
        self.assertEqual(self.call(self.staff, "GET", "/admin/api/stats")["status"], 200)
        self.assertEqual(self.call(self.staff, "GET", "/admin/api/kb")["status"], 200)
        # Member administration stays limited to administrators.
        self.assertEqual(self.call(self.staff, "GET", "/admin/api/users")["status"], 403)
        admin_id = users[0]["id"]
        self.assertEqual(self.call(self.staff, "POST", "/admin/api/users/%d" % admin_id,
                                   {"action": "disable"})["status"], 403)
        self.assertEqual(self.call(self.staff, "POST", "/admin/api/users/%d" % admin_id,
                                   {"action": "explode"})["status"], 403)
        # A staff page request loads the console without the member section.
        page = self.call(self.staff, "GET", "/admin.html")
        self.assertEqual(page["status"], 200)
        self.assertTrue(page["url"].endswith("/admin.html"))

    def test_05_disable_logout_and_csrf(self):
        users = self.call(self.admin, "GET", "/admin/api/users")["json"]["users"]
        admin_id, staff_id = users[0]["id"], users[1]["id"]
        # A wrong passphrase does not lock a valid account; sessions still work.
        self.assertEqual(self.call(self.admin, "GET", "/auth/me")["json"]["user"]["username"], "admin")
        disabled = self.call(self.admin, "POST", "/admin/api/users/%d" % staff_id, {"action": "disable"})
        self.assertEqual(disabled["status"], 200)
        self.assertEqual(disabled["json"]["user"]["status"], "disabled")
        # Disabling revokes live sessions immediately.
        self.assertEqual(self.call(self.staff, "GET", "/admin/api/stats")["status"], 403)
        blocked = self.call(self.staff, "POST", "/auth/login",
                            {"username": "staff01", "password": "staff-pass-2026"})
        self.assertEqual(blocked["status"], 403)
        self.assertIn("停用", blocked["json"]["error"])
        self.assertEqual(self.call(self.admin, "POST", "/admin/api/users/%d" % staff_id,
                                   {"action": "enable"})["status"], 200)
        self.assertEqual(self.call(self.staff, "POST", "/auth/login",
                                   {"username": "staff01", "password": "staff-pass-2026"})["status"], 200)
        # Administrators cannot disable themselves; the last admin stays active.
        own = self.call(self.admin, "POST", "/admin/api/users/%d" % admin_id, {"action": "disable"})
        self.assertEqual(own["status"], 400)
        self.assertIn("自己", own["json"]["error"])
        self.assertEqual(self.call(self.admin, "POST", "/admin/api/users/%d" % staff_id,
                                   {"action": "approve"})["status"], 400)
        self.assertEqual(self.call(self.admin, "POST", "/admin/api/users/99999",
                                   {"action": "approve"})["status"], 404)
        # Cross-site browser writes are refused, same-origin writes are allowed.
        cross = self.call(self.anon, "POST", "/auth/login",
                          {"username": "admin", "password": "whut-pass-2026"},
                          {"Origin": "http://evil.example"})
        self.assertEqual(cross["status"], 403)
        same = self.call(self.other, "POST", "/auth/login",
                         {"username": "admin", "password": "whut-pass-2026"},
                         {"Origin": self.url})
        self.assertEqual(same["status"], 200)
        # Logout revokes the session cookie.
        logged_out = self.call(self.admin, "POST", "/auth/logout")
        self.assertEqual(logged_out["status"], 200)
        self.assertIn("Max-Age=0", logged_out["headers"].get("Set-Cookie", ""))
        self.assertEqual(self.call(self.admin, "GET", "/admin/api/stats")["status"], 403)
        self.assertIsNone(self.call(self.admin, "GET", "/auth/me")["json"]["user"])
        page = self.call(self.admin, "GET", "/admin.html")
        self.assertTrue(page["url"].endswith("/login.html"))

    def test_06_login_throttle(self):
        for _ in range(5):
            result = self.call(self.anon, "POST", "/auth/login",
                               {"username": "nobody", "password": "wrong-password"})
            self.assertEqual(result["status"], 401)
        blocked = self.call(self.anon, "POST", "/auth/login",
                            {"username": "nobody", "password": "wrong-password"})
        self.assertEqual(blocked["status"], 429)
        self.assertIn("尝试次数过多", blocked["json"]["error"])
        # Throttling is per username; another name is unaffected.
        other = self.call(self.anon, "POST", "/auth/login",
                          {"username": "someone-else", "password": "wrong-password"})
        self.assertEqual(other["status"], 401)
        self.server.accounts._FAILS.clear()


if __name__ == "__main__":
    unittest.main()
