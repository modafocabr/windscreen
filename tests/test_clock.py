import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import windscreen as ws  # noqa: E402


class FakeGate:
    source = "teste"

    def __init__(self, ok=False):
        self.ok = ok

    def ready(self):
        return self.ok


class ClockGateTest(unittest.TestCase):
    def test_ready_file_latches(self):
        path = os.path.join(tempfile.mkdtemp(), "ok")
        g = ws.ClockGate(path, True, check=lambda: self.fail("com arquivo o kernel nao e consultado"))
        g.CHECK_S = 0
        self.assertFalse(g.ready())
        open(path, "w").close()
        self.assertTrue(g.ready())
        os.remove(path)
        self.assertTrue(g.ready())  # pronto fica pronto

    def test_kernel_check_is_throttled(self):
        calls = []
        g = ws.ClockGate("", True, check=lambda: calls.append(1) and False)
        self.assertFalse(g.ready())
        self.assertFalse(g.ready())
        self.assertEqual(len(calls), 1)  # a segunda veio antes de CHECK_S
        g.check = lambda: True
        g._next = 0
        self.assertTrue(g.ready())

    def test_wait_off_is_always_ready(self):
        g = ws.ClockGate("/nao/existe", False, check=lambda: False)
        self.assertTrue(g.ready())

    def test_kernel_status(self):
        self.assertTrue(ws.kernel_sync_ok(0, 0x2000))           # TIME_OK, STA_NANO
        self.assertTrue(ws.kernel_sync_ok(1, 0))                # segundo bissexto marcado: sincronizado
        self.assertFalse(ws.kernel_sync_ok(0, ws.STA_UNSYNC))
        self.assertFalse(ws.kernel_sync_ok(ws.TIME_ERROR, 0))
        self.assertFalse(ws.kernel_sync_ok(-1, 0))

    def test_outside_linux_is_ready(self):
        real = ws.sys.platform
        ws.sys.platform = "win32"
        try:
            self.assertTrue(ws.kernel_clock_synced())
        finally:
            ws.sys.platform = real

    @unittest.skipUnless(sys.platform.startswith("linux"), "adjtimex so existe no Linux")
    def test_adjtimex_answers(self):
        self.assertIn(ws.kernel_clock_synced(), (True, False))


class StoreClockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "wind.db")
        self.gate = FakeGate(False)
        self.store = ws.Store(self.path, clock=self.gate)
        self.off = 0.0
        self.store.offset = lambda: self.off

    def tearDown(self):
        self.store.db.close()

    def rows(self):
        c = sqlite3.connect(self.path)
        try:
            return c.execute("SELECT ts, mean FROM samples ORDER BY ts").fetchall()
        finally:
            c.close()

    def test_nothing_written_until_ready_then_same_ts(self):
        now = int(time.time()) // 5 * 5
        self.store.add_sample(now - 10, 8.0, 9.0, 10.0, 5, off=0.0)
        self.store.add_sample(now - 5, 9.0, 10.0, 10.0, 5, off=0.0)
        self.assertEqual(self.store.flush(), 0)
        self.assertEqual(self.rows(), [])
        h = self.store.history(900)                    # a tela continua vendo as amostras
        self.assertEqual(sum(1 for v in h["mean"] if v is not None), 2)
        self.gate.ok = True
        self.assertEqual(self.store.flush(), 2)
        self.assertEqual(self.rows(), [(now - 10, 8.0), (now - 5, 9.0)])

    def test_forward_jump_restamps_held_samples(self):
        self.store.add_sample(1000000, 8.0, 9.0, 10.0, 5, off=0.0)
        self.store.add_sample(1000005, 9.0, 10.0, 10.0, 5, off=0.0)
        self.off = 3601.0                              # chrony/GPS adiantou o relogio 1 h
        self.gate.ok = True
        self.assertEqual(self.store.flush(), 2)
        self.assertEqual(self.rows(), [(1003600, 8.0), (1003605, 9.0)])
        c = sqlite3.connect(self.path)
        day = c.execute("SELECT day, gust_ts FROM days").fetchone()
        c.close()
        self.assertEqual(day[1], 1003605)
        self.assertEqual(day[0], ws.datetime.datetime.fromtimestamp(1003605).strftime("%Y-%m-%d"))

    def test_bucket_closed_after_the_jump_is_restamped(self):
        self.gate.ok = True
        self.off = -1800.0   # o bloco comecou antes de o relogio voltar meia hora
        self.store.add_sample(1000000, 8.0, 9.0, 10.0, 5, off=0.0)
        self.store.flush()
        self.assertEqual(self.rows(), [(998200, 8.0)])

    def test_backward_ts_never_overwrites(self):
        self.gate.ok = True
        t = 2000000
        self.store.add_sample(t, 8.0, 9.0, 10.0, 5)
        self.assertEqual(self.store.flush(), 1)
        self.store.add_sample(t - 3600, 30.0, 40.0, 10.0, 5)   # relogio 1 h atrasado
        self.store.add_sample(t, 31.0, 41.0, 10.0, 5)          # mesmo bloco de novo
        self.assertEqual(self.store.flush(), 0)
        self.assertEqual(self.rows(), [(t, 8.0)])
        c = sqlite3.connect(self.path)
        n, gust = c.execute("SELECT SUM(n), MAX(gust) FROM days").fetchone()
        c.close()
        self.assertEqual((n, gust), (1, 9.0))                  # resumo do dia intacto
        self.store.add_sample(t - 30, 7.0, 8.0, 10.0, 5)        # dentro da margem: vale
        self.store.add_sample(t + 5, 7.5, 8.0, 10.0, 5)
        self.assertEqual(self.store.flush(), 2)
        self.assertEqual([r[0] for r in self.rows()], [t - 30, t, t + 5])

    def test_failed_batch_does_not_move_the_reference(self):
        self.gate.ok = True
        t = 3000000
        for i in range(60):                                    # 5 min de fila (disco parado)
            self.store.add_sample(t + i * 5, 8.0, 9.0, 10.0, 5)
        real = self.store._write_sample
        state = {"calls": 0}

        def fails_late(*a):
            state["calls"] += 1
            if state["calls"] == 50:
                raise sqlite3.OperationalError("disk I/O error")
            return real(*a)

        self.store._write_sample = fails_late
        with self.assertRaises(sqlite3.OperationalError):
            self.store.flush()
        self.store._write_sample = real
        self.assertEqual(self.store.flush(), 60)

    def test_record_waits_for_the_clock_and_follows_the_jump(self):
        wind = ws.Wind(self.store)
        wind.record.update({"v": 30.0, "ts": 1000.0})
        wind.record_off = ws.wall_offset() - 3600     # o relogio adiantou 1 h depois do recorde
        wind.record_dirty = True
        wind.tick()
        self.assertIsNone(self.store.get("record"))
        self.gate.ok = True
        wind.tick()
        self.assertAlmostEqual(self.store.get("record")["ts"], 4600.0, delta=1)


class PowerCutTest(unittest.TestCase):
    """Fim a fim: o Pi volta de um corte com o relogio 2 h atrasado, o vento chega, o chrony
    acerta o relogio com um passo. Nada pode cair no passado nem substituir amostra antiga."""

    def test_power_cut(self):
        real_time, real_mono = ws.time.time, ws.time.monotonic
        clk = {"m": 1000000.0, "off": real_time() - 1000000.0 - 7200}
        ws.time.monotonic = lambda: clk["m"]
        ws.time.time = lambda: clk["m"] + clk["off"]
        d = tempfile.mkdtemp()
        gate = FakeGate(False)
        store = ws.Store(os.path.join(d, "wind.db"), clock=gate)
        try:
            # amostra verdadeira de antes do corte, onde o relogio atrasado vai cair
            victim = int(ws.time.time() + 20) // 5 * 5
            store.db.execute("INSERT INTO samples(ts,mean,gust,angle,n) VALUES(?,?,?,?,?)",
                             (victim, 5.0, 6.0, 0.0, 10))
            store.db.commit()
            store.max_ts = None   # como se o banco tivesse so essa, sem a referencia
            wind = ws.Wind(store)
            start_true = clk["m"] + clk["off"] + 7200
            for i in range(120):                       # 60 s de vento com o relogio errado
                wind.on_wind(ws.time.time(), 5.0, 0.3)
                clk["m"] += 0.5
                if i % 20 == 0:
                    wind.tick()
                    store.flush()
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 1)
            clk["off"] += 7200                         # chrony da o passo
            gate.ok = True
            for i in range(40):
                wind.on_wind(ws.time.time(), 6.0, 0.3)
                clk["m"] += 0.5
            clk["m"] += 10
            wind.tick()
            store.flush()
            rows = store.db.execute("SELECT ts, mean FROM samples ORDER BY ts").fetchall()
            self.assertIn((victim, 5.0), rows)          # a verdadeira ficou
            new = [r for r in rows if r != (victim, 5.0)]
            self.assertGreaterEqual(len(new), 15)       # ~80 s de blocos de 5 s
            for ts, _ in new:
                self.assertGreaterEqual(ts, start_true - 5)
                self.assertLessEqual(ts, ws.time.time())
        finally:
            ws.time.time, ws.time.monotonic = real_time, real_mono
            store.db.close()


if __name__ == "__main__":
    unittest.main()
