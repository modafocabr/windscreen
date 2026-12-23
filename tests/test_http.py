import http.client
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import windscreen as ws  # noqa: E402


class FakeWind:
    sk_auth = None

    def __init__(self):
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)

    def state(self, extra=None):
        st = {"active": True, "speed": 10.0, "angle": -30.0, "record": {}}
        st.update(extra or {})
        return st

    def live(self):
        return {"seq": 1, "s": 10.0, "a": -30.0, "t": 0}


class FakeStore:
    def history(self, secs):
        return []

    def top_days(self, n):
        return []


class FakeKiosk:
    on = False
    dismissed = False

    def __init__(self):
        self.dismiss_calls = 0
        self.where = None

    def dismiss(self):
        self.dismiss_calls += 1

    def report_where(self, d):
        self.where = d

    def stream_seen(self):
        self.seen = getattr(self, "seen", 0) + 1


class GateUnitTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(ws.CFG)

    def tearDown(self):
        ws.CFG.clear()
        ws.CFG.update(self.saved)

    def test_host_allowed(self):
        ws.CFG["allowed_hosts"] = "openplotter,wind.example.com"
        for h in ("127.0.0.1:8099", "[::1]:8099", "localhost:8099", "Wind.Example.com", "openplotter"):
            self.assertTrue(ws.host_allowed(h), h)
        for h in ("", None, "evil.com", "wind.example.com.evil.com"):
            self.assertFalse(ws.host_allowed(h), h)

    def test_client_allowed_default_and_narrowed(self):
        self.assertTrue(ws.client_allowed("192.168.1.20"))
        self.assertFalse(ws.client_allowed("8.8.8.8"))
        ws.CFG["allowed_nets"] = "127.0.0.0/8,::1/128,100.64.0.0/10"
        self.assertFalse(ws.client_allowed("192.168.1.20"))
        self.assertTrue(ws.client_allowed("100.112.32.19"))
        self.assertTrue(ws.client_allowed("::ffff:127.0.0.1"))

    def test_forwarded_client(self):
        self.assertEqual(ws.forwarded_client("127.0.0.1", "8.8.8.8, 100.1.2.3"), "100.1.2.3")
        self.assertEqual(ws.forwarded_client("192.168.0.2", "100.1.2.3"), "192.168.0.2")
        self.assertEqual(ws.forwarded_client("127.0.0.1", "junk"), "")


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(ws.CFG)
        ws.CFG["allowed_hosts"] = "openplotter,wind.example.com"
        ws.CFG["max_streams"] = 2
        self.kiosk = FakeKiosk()
        self.srv = ws.Server(("127.0.0.1", 0), ws.make_handler(FakeWind(), FakeStore(), self.kiosk))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        ws.CFG.clear()
        ws.CFG.update(self.saved)

    def req(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest(method, path, skip_host=True)
        hs = {"Host": "127.0.0.1:%d" % self.port}
        hs.update(headers or {})
        for k, v in hs.items():
            if v is not None:
                c.putheader(k, v)
        if body is not None:
            c.putheader("Content-Length", str(len(body)))
        c.endheaders(body)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_state_has_no_cors(self):
        r, _ = self.req("GET", "/api/state")
        self.assertEqual(r.status, 200)
        self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))

    def test_host_and_network_gate(self):
        self.assertEqual(self.req("GET", "/api/state", {"Host": "evil.com"})[0].status, 421)
        self.assertEqual(self.req("GET", "/api/state", {"Host": "wind.example.com"})[0].status, 200)
        self.assertEqual(self.req("GET", "/api/state", {"X-Forwarded-For": "100.112.1.2"})[0].status, 200)
        self.assertEqual(self.req("GET", "/api/state", {"X-Forwarded-For": "8.8.8.8"})[0].status, 403)
        self.assertEqual(self.req("GET", "/", {"X-Forwarded-For": "junk"})[0].status, 403)

    def test_dismiss_only_local_with_header(self):
        self.assertEqual(self.req("POST", "/api/dismiss", body=b"")[0].status, 403)
        self.assertEqual(self.req("POST", "/api/dismiss", {"X-Windscreen": "1", "X-Forwarded-For": "100.1.1.1"},
                                  body=b"")[0].status, 403)
        self.assertEqual(self.kiosk.dismiss_calls, 0)
        self.assertEqual(self.req("POST", "/api/dismiss", {"X-Windscreen": "1"}, body=b"")[0].status, 200)
        self.assertEqual(self.kiosk.dismiss_calls, 1)

    def test_where_only_local(self):
        self.assertEqual(self.req("POST", "/api/where", {"X-Forwarded-For": "100.1.1.1"}, body=b"{}")[0].status, 403)
        self.assertEqual(self.req("POST", "/api/where", body=b'{"x":1}')[0].status, 200)
        self.assertEqual(self.kiosk.where, {"x": 1})

    def open_stream(self, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/stream", headers=headers or {})
        return c, c.getresponse()

    def test_stream_cap_spares_the_pi_screen(self):
        via_proxy = {"X-Forwarded-For": "100.112.1.2"}   # como chega pelo Caddy
        socks = []
        try:
            for _ in range(2):
                c, r = self.open_stream(via_proxy)
                self.assertEqual(r.status, 200)
                socks.append(c)
            c, r = self.open_stream(via_proxy)
            socks.append(c)
            self.assertEqual(r.status, 503)
            r.read()
            # a tela do proprio Pi continua entrando com as vagas cheias
            c, r = self.open_stream()
            socks.append(c)
            self.assertEqual(r.status, 200)
        finally:
            for c in socks:
                c.close()

    def test_only_the_local_kiosk_stream_counts(self):
        c, r = self.open_stream({"X-Forwarded-For": "100.112.1.2"})
        self.assertEqual(r.status, 200)
        r.fp.readline()
        c.close()
        self.assertEqual(getattr(self.kiosk, "seen", 0), 0)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/stream?kiosk=1", headers={"X-Forwarded-For": "100.112.1.2"})
        r = c.getresponse()
        r.fp.readline()
        c.close()
        self.assertEqual(getattr(self.kiosk, "seen", 0), 0)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/stream?kiosk=1")
        r = c.getresponse()
        for _ in range(4):
            r.fp.readline()
        # o servidor avisa o kiosk logo depois de escrever o evento: espera um pouco por ele
        ends = time.time() + 2
        while not getattr(self.kiosk, "seen", 0) and time.time() < ends:
            time.sleep(0.02)
        c.close()
        self.assertGreaterEqual(getattr(self.kiosk, "seen", 0), 1)


if __name__ == "__main__":
    unittest.main()
