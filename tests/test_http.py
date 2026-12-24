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


    def read_events(self, r, until, limit_s=5.0):
        """Le eventos SSE ate achar o nome em `until` ou o servidor fechar. Devolve os nomes."""
        names, ends = [], time.monotonic() + limit_s
        while time.monotonic() < ends:
            line = r.fp.readline()
            if not line:
                names.append("<fim>")
                break
            if line.startswith(b"event: "):
                names.append(line[7:].strip().decode())
                if names[-1] == until:
                    break
        return names

    def stream_until_end(self, headers=None):
        """Abre um stream com STREAM_MAX_S curto e le ate o fim. Devolve (nomes, segundos entre o
        bye e o fim da conexao, resposta)."""
        saved = ws.STREAM_MAX_S
        ws.STREAM_MAX_S = 1.5
        try:
            c, r = self.open_stream(headers)
            names, bye_at, end_at = [], None, None
            ends = time.monotonic() + 5
            while time.monotonic() < ends:
                line = r.fp.readline()
                if not line:
                    end_at = time.monotonic()
                    names.append("<fim>")
                    break
                if line.startswith(b"event: "):
                    names.append(line[7:].strip().decode())
                    if names[-1] == "bye":
                        bye_at = time.monotonic()
            c.close()
        finally:
            ws.STREAM_MAX_S = saved
        gap = end_at - bye_at if bye_at is not None and end_at is not None else None
        return names, gap, r

    def test_remote_stream_says_bye_and_closes_at_once(self):
        names, gap, r = self.stream_until_end({"X-Forwarded-For": "100.112.1.2"})
        self.assertEqual(names[0], "state")
        # antes o socket ficava aberto 30 s depois do fim, sem mandar nada
        self.assertEqual(names[-2:], ["bye", "<fim>"])
        self.assertLess(gap, 1.0)
        self.assertEqual(r.getheader("Connection"), "close")

    def test_pi_screen_stream_also_changes_with_bye(self):
        # a tela do Pi tambem troca de conexao: uma pagina travada para de reabrir e o
        # windscreen percebe (stream_seen para) e reabre o Chromium
        names, gap, _ = self.stream_until_end()
        self.assertEqual(names[-2:], ["bye", "<fim>"])
        self.assertLess(gap, 1.0)

    def test_stream_slots_full_answers_503_and_closes(self):
        via_proxy = {"X-Forwarded-For": "100.112.1.2"}
        socks = []
        try:
            for _ in range(2):
                c, r = self.open_stream(via_proxy)
                socks.append(c)
            c, r = self.open_stream(via_proxy)
            socks.append(c)
            self.assertEqual(r.status, 503)
            self.assertEqual(r.getheader("Connection"), "close")
            r.read()
            self.assertEqual(r.fp.read(1) if r.fp else b"", b"")
        finally:
            for c in socks:
                c.close()

    def test_state_keeps_coming_when_the_wall_clock_steps_back(self):
        real = ws.time.time
        base = real()
        steps = iter(range(10 ** 6))
        # relogio de parede andando para tras a cada leitura (como um passo do chrony para tras)
        ws.time.time = lambda: base - 3600 - next(steps)
        try:
            c, r = self.open_stream()
            names = []
            ends = time.monotonic() + 3.5
            while time.monotonic() < ends and names.count("state") < 3:
                line = r.fp.readline()
                if line.startswith(b"event: "):
                    names.append(line[7:].strip().decode())
            c.close()
        finally:
            ws.time.time = real
        self.assertGreaterEqual(names.count("state"), 3)


if __name__ == "__main__":
    unittest.main()
