"""Cookies, sessions and the cross-site checks of the web extension and Play (docs/cookies.md): the attributes of
every cookie, the lifetime of the Stay signed in cookie, the headers that keep a session id from leaving the
site, the Origin check of every POST, the action check of every request that changes something, and that the
core keeps no session id or key in the clear.

    python3 -m unittest discover -s tests -p "test_cookies.py"
"""
import http.client
import os
import re
import sys
import unittest
from urllib.parse import urlencode

from test_adapters import Browser, Stack
from test_core import ROOT
from test_play import HOST, PlayStack
from test_stay_signed_in import post_raw

sys.path.insert(0, ROOT)
from adapters import web as W  # noqa: E402

NINETY_DAYS = 90 * 86400
SID = "A" * 22


def raw(port, method, path, form=None, headers=None):
    """One request to the web extension, with the Host the tests use: (status, {header: [values]}, body)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": "parlornet.org:6500"}
    if form is not None:
        h["Content-Type"] = "application/x-www-form-urlencoded"
    h.update(headers or {})
    c.request(method, path, body=urlencode(form) if form is not None else None, headers=h)
    r = c.getresponse()
    body = r.read().decode("latin-1")
    out = {}
    for k, v in r.getheaders():
        out.setdefault(k.lower(), []).append(v)
    c.close()
    return r.status, out, body


class Attributes(unittest.TestCase):
    def test_the_session_cookie(self):
        plain = W.set_cookie({"proto": "http"}, SID)
        self.assertEqual(plain, "Set-Cookie: pn=%s; Path=/; HttpOnly; SameSite=Lax\r\n" % SID)
        self.assertEqual(W.set_cookie({"proto": None}, SID), plain)
        self.assertEqual(W.set_cookie({"proto": "https"}, SID),
                         "Set-Cookie: pn=%s; Path=/; HttpOnly; SameSite=Lax; Secure\r\n" % SID)
        self.assertNotIn("Max-Age", plain)                      # it ends with the browser
        self.assertNotIn("Expires", plain)
        self.assertNotIn("Domain", plain)                       # for this host only

    def test_the_key_cookie(self):
        key = "K" * 22
        http_ = W.set_key_cookie({"proto": "http"}, "ann", key)
        self.assertEqual(http_, "Set-Cookie: pnkey=ann.%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax\r\n"
                         % (key, NINETY_DAYS))
        self.assertTrue(W.set_key_cookie({"proto": "https"}, "ann", key).endswith("SameSite=Lax; Secure\r\n"))
        self.assertEqual(W.KEY_COOKIE_SECS, NINETY_DAYS)         # as long as the core keeps a key nobody uses
        self.assertNotIn("Domain", http_)

    def test_the_cleared_cookies(self):
        for text in (W.CLEAR_COOKIE, W.CLEAR_KEY):
            self.assertIn("Max-Age=0", text)
            self.assertIn("Path=/;", text)
            self.assertRegex(text, r"^Set-Cookie: pn(key)?=;")


class Origins(unittest.TestCase):
    def check(self, origin, host="parlornet.org:6500", hosts=(), url=""):
        old = (list(W.HOSTS), W.PUBLIC_URL[0])
        W.HOSTS[:] = list(hosts)
        W.PUBLIC_URL[0] = url
        try:
            headers = {"host": host}
            if origin is not None:
                headers["origin"] = origin
            return W.origin_ok({"headers": headers})
        finally:
            W.HOSTS[:] = old[0]
            W.PUBLIC_URL[0] = old[1]

    def test_no_origin_passes_as_for_an_old_browser(self):
        self.assertTrue(self.check(None))

    def test_the_sites_own_origin_passes(self):
        self.assertTrue(self.check("http://parlornet.org:6500"))
        self.assertTrue(self.check("https://PARLORNET.org:6500"))
        self.assertTrue(self.check("https://games.example.org", host="games.example.org"))
        self.assertTrue(self.check("https://games.example.org", host="127.0.0.1:6500", url="https://games.example.org/"))
        self.assertTrue(self.check("https://games.example.org", host="127.0.0.1:6500", hosts=["games.example.org"]))

    def test_another_site_does_not(self):
        for origin in ("http://evil.example", "https://parlornet.org.evil.example", "http://evil.example:6500",
                       "null", "", "file://", "ftp://parlornet.org:6500", "http://parlornet.org:6500/x"):
            self.assertFalse(self.check(origin), origin)


class Web(Stack):
    """The web extension with its own checks."""

    def test_every_page_has_the_headers_that_keep_the_session_id_on_the_site(self):
        for path in ("/welcome.htm", "/login.htm", "/signup.htm", "/nothing-here.htm"):
            st, h, _ = raw(self.web_port, "GET", path)
            self.assertEqual(h.get("referrer-policy"), ["same-origin"], path)
            self.assertEqual(h.get("x-frame-options"), ["DENY"], path)
        st, h, _ = raw(self.web_port, "GET", "/img/parlor.gif")
        self.assertEqual(h.get("referrer-policy"), ["same-origin"])
        self.assertNotIn("x-frame-options", h)                  # only a page can be framed to be clicked

    def test_a_post_from_another_site_is_refused_and_one_from_this_site_is_not(self):
        form = {"n": "mia", "k": "Mia-pass-1"}
        for path, data in (("/login.htm", form), ("/signup.htm", {"n": "mia", "agree": "yes"}),
                           ("/report.htm", {"what": "x"})):
            for origin in ("http://evil.example", "null"):
                st, h, body = raw(self.web_port, "POST", path, data, {"Origin": origin})
                self.assertEqual(st, 403, (path, origin))
                self.assertIn("That request did not come from this site.", body)
                self.assertNotIn("set-cookie", h)
            st, _, _ = raw(self.web_port, "POST", path, data, {"Origin": "http://parlornet.org:6500"})
            self.assertNotEqual(st, 403, path)
            st, _, _ = raw(self.web_port, "POST", path, data)           # an old browser sends none
            self.assertNotEqual(st, 403, path)
        self.assertEqual(raw(self.web_port, "GET", "/welcome.htm", None, {"Origin": "http://evil.example"})[0], 200)

    def test_nothing_signs_in_from_a_form_on_another_site(self):
        b = Browser(self.web_port)
        b.login("zed", "Zed-pass-1")                                    # the account
        st, h, _ = raw(self.web_port, "POST", "/login.htm", {"n": "zed", "k": "Zed-pass-1"},
                       {"Origin": "http://evil.example"})
        self.assertEqual(st, 403)
        self.assertNotIn("set-cookie", h)

    def test_every_request_that_changes_something_needs_the_action_check(self):
        b = Browser(self.web_port)
        b.login("cec", "Cec-pass-1")
        keep = b.keep()
        for path in W.ACTIONS:
            st, _, _, body = b.get("%s?t=1&g=reversi/1&n=all&w=1" % path)       # a session, but no x=
            self.assertIn("That link is out of date.", body, path)
            st, _, _, body = b.get("%s?t=1&g=reversi/1&n=all&w=1&x=0000000000000000" % path)   # a wrong x=
            self.assertIn("That link is out of date.", body, path)
        st, _, ct, body = b.get("/seq.htm?t=1&w=1")                               # watching a table is a change
        self.assertIn("That link is out of date.", body)
        st, _, ct, body = b.get("/seq.htm?t=1&w=1&x=0000000000000000")
        self.assertIn("That link is out of date.", body)
        st, _, ct, body = b.get("/seq.htm?t=1&w=1&" + keep)                       # the page's own poll carries it
        self.assertNotIn("out of date", body)
        st, _, ct, body = b.get("/seq.htm?t=1")                                   # reading the number needs none
        self.assertEqual(ct, "text/plain")

    def test_a_signed_in_post_needs_the_action_check_too(self):
        b = Browser(self.web_port)
        b.login("dax", "Dax-pass-1")
        st, _, _, body = b.post("/new.htm", {"g": "reversi/1"})
        self.assertIn("That link is out of date.", body)

    def test_a_visit_with_the_key_cookie_starts_its_90_days_again(self):
        Browser(self.web_port).login("kay", "Kay-pass-1")
        st, loc, cookies = post_raw(self.web_port, "/login.htm", {"n": "kay", "k": "Kay-pass-1", "stay": "1"})
        key = [v for v in cookies if v.startswith("pnkey=")][0].split(";")[0].split("=", 1)[1]
        self.assertIn("Max-Age=%d;" % NINETY_DAYS, [v for v in cookies if v.startswith("pnkey=")][0])
        st, h, _ = raw(self.web_port, "GET", "/lobby.htm", None, {"Cookie": "pnkey=" + key})
        self.assertEqual(st, 302)
        got = {v.split("=", 1)[0]: v for v in h["set-cookie"]}
        self.assertEqual(got["pnkey"], "pnkey=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax" % (key, NINETY_DAYS))
        self.assertRegex(got["pn"], r"^pn=[A-Za-z0-9_-]{22}; Path=/; HttpOnly; SameSite=Lax$")


class PlayCookies(PlayStack):
    def test_the_key_cookie_starts_its_90_days_again_with_each_session_and_is_never_longer(self):
        w, h = self.signed_in("pip", "Pip-pass-word")
        r = w.req("KEY", "NEW")
        handle = [l.split("\t")[1] for l in r if l.startswith("HANDLE\t")][0]
        resp, _ = self.http("POST", "/play/session", "h=" + handle, {"Origin": self.origin})
        cookie = resp.getheader("Set-Cookie")
        self.assertRegex(cookie, r"^pnplaykey=pip\.[A-Za-z0-9_-]{22}; Max-Age=%d; Path=/play/; HttpOnly; SameSite=Strict\Z"
                                 % NINETY_DAYS)
        value = re.match(r"pnplaykey=([^;]+);", cookie).group(1)
        w2 = self.ws(cookie="pnplaykey=" + value)
        w2.recv()
        r = w2.req("SESSION")
        self.assertEqual(r[-1], "OK\tpip")
        handle = [l.split("\t")[1] for l in r if l.startswith("HANDLE\t")][0]
        resp, _ = self.http("POST", "/play/session", "h=" + handle,
                            {"Origin": self.origin, "Cookie": "pnplaykey=" + value})
        cookies = [v for k, v in resp.getheaders() if k.lower() == "set-cookie"]
        self.assertEqual(len(cookies), 2, cookies)
        self.assertRegex(cookies[0], r"^pnplay=[A-Za-z0-9_-]{22}; Path=/play/; HttpOnly; SameSite=Strict\Z")
        self.assertEqual(cookies[1], "pnplaykey=%s; Max-Age=%d; Path=/play/; HttpOnly; SameSite=Strict"
                         % (value, NINETY_DAYS))

    def test_a_session_without_a_key_cookie_sets_only_the_session_cookie(self):
        w, h = self.signed_in("quo", "Quo-pass-word")
        handle = [l.split("\t")[1] for l in w.req("KEY", "NEW") if l.startswith("HANDLE\t")]
        self.assertEqual(len(handle), 1)
        w3, h3 = self.signed_in("rae", "Rae-pass-word")
        resp, _ = self.http("POST", "/play/session", "h=" + h3, {"Origin": self.origin})
        cookies = [v for k, v in resp.getheaders() if k.lower() == "set-cookie"]
        self.assertEqual(len(cookies), 1)
        self.assertTrue(cookies[0].startswith("pnplay="))
        self.assertNotIn("Max-Age", cookies[0])

    def test_a_post_with_another_origin_is_refused(self):
        for origin in ("http://evil.example", "null"):
            resp, _ = self.http("POST", "/play/session", "out=1", {"Origin": origin})
            self.assertEqual(resp.status, 403, origin)
            self.assertIsNone(resp.getheader("Set-Cookie"))
            resp, _ = self.http("POST", "/play/push", "op=off", {"Origin": origin})
            self.assertEqual(resp.status, 403, origin)


class CoreKeepsNoSecrets(unittest.IsolatedAsyncioTestCase):
    """The session id and the key are 128 random bits, and the database holds only their SHA-256."""

    async def test_the_store_has_no_session_id_or_key(self):
        from test_auth import frontend, say, server
        from parlord.accounts import SID_RE
        srv = server("password")
        c = frontend("web")
        self.assertTrue((await say(srv, c, "REGISTER", "ann")).startswith("ASK"))
        await say(srv, c, "ANSWER", "password", "Ann-pass-1")
        r = await say(srv, c, "ANSWER", "confirm", "Ann-pass-1")
        sid = r.split("\t")[1]
        self.assertRegex(sid, SID_RE.pattern)
        self.assertEqual(len(sid), 22)                          # 16 random bytes, in base 64
        key = (await say(srv, c, "KEY", "NEW", "a browser")).split("\t")[1]
        self.assertEqual(len(key), 22)
        dump = "\n".join(str(row) for t in ("sessions", "signin_keys") for row in srv.store.db.execute("SELECT * FROM %s" % t))
        self.assertNotIn(sid, dump)
        self.assertNotIn(key, dump)
        import hashlib
        self.assertIn(hashlib.sha256(sid.encode()).hexdigest(), dump)
        self.assertIn(hashlib.sha256(key.encode()).hexdigest(), dump)
        other = frontend("web")
        r2 = await say(srv, other, "SIGNIN", "ann")
        self.assertTrue(r2.startswith("ASK"))
        r2 = await say(srv, other, "ANSWER", "password", "Ann-pass-1")
        self.assertNotEqual(r2.split("\t")[1], sid)             # a new sign-in, a new id


if __name__ == "__main__":
    unittest.main()
