import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import windscreen as ws  # noqa: E402


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "wind.db")
        self.store = ws.Store(self.path)

    def tearDown(self):
        self.store.db.close()

    def count(self):
        c = sqlite3.connect(self.path)
        try:
            return c.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        finally:
            c.close()

    def test_samples_wait_in_memory_until_flush(self):
        now = int(time.time()) // 5 * 5
        for i in range(12):
            self.store.add_sample(now - 60 + i * 5, 10.0, 12.0, -30.0, 10)
        self.assertEqual(self.count(), 0)
        # o historico ja enxerga as amostras da fila
        h = self.store.history(900)
        self.assertGreater(sum(1 for v in h["mean"] if v is not None), 0)
        self.assertEqual(self.store.flush(), 12)
        self.assertEqual(self.count(), 12)
        self.assertEqual(self.store.flush(), 0)
        h2 = self.store.history(900)
        self.assertEqual(h["mean"], h2["mean"])

    def test_days_summary_and_day_max_include_pending(self):
        now = int(time.time()) // 5 * 5
        self.store.add_sample(now - 10, 8.0, 9.0, 10.0, 5, (40.0, 8.0))
        self.store.add_sample(now - 5, 9.0, 15.0, 10.0, 5, (40.1, 8.1))
        mid = ws.local_midnight(now)
        if now - 10 >= mid:
            self.assertEqual(self.store.day_max(mid), (15.0, now - 5))
        days = self.store.top_days(30)  # top_days grava a fila antes
        self.assertEqual(self.count(), 2)
        self.assertEqual(days[0]["gust"], 15.0)
        self.assertEqual(days[0]["lat"], 40.1)

    def test_failed_flush_keeps_samples(self):
        now = int(time.time()) // 5 * 5
        self.store.add_sample(now - 5, 8.0, 9.0, 10.0, 5)
        real = self.store._write_sample

        def boom(*a):
            raise sqlite3.OperationalError("disk I/O error")

        self.store._write_sample = boom
        with self.assertRaises(sqlite3.OperationalError):
            self.store.flush()
        self.assertEqual(len(self.store.pending), 1)
        self.store._write_sample = real
        self.assertEqual(self.store.flush(), 1)
        self.assertEqual(self.count(), 1)


    def test_bad_row_does_not_block_the_rest(self):
        now = int(time.time()) // 5 * 5
        for i in range(3):
            self.store.add_sample(now - 15 + i * 5, 8.0, 9.0, 10.0, 5)
        bad_ts = now - 10
        real = self.store._write_sample

        def picky(ts, *a):
            if ts == bad_ts:
                raise sqlite3.IntegrityError("linha ruim")
            return real(ts, *a)

        self.store._write_sample = picky
        for _ in range(ws.Store.FLUSH_ROW_BY_ROW_AFTER):
            with self.assertRaises(sqlite3.IntegrityError):
                self.store.flush()
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.store.flush(), 2)        # linha a linha: so a ruim fica de fora
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.store.pending, [])
        self.assertEqual(self.store.flush_fails, 0)

    def test_row_by_row_keeps_everything_when_the_disk_fails(self):
        now = int(time.time()) // 5 * 5
        self.store.add_sample(now - 5, 8.0, 9.0, 10.0, 5)
        self.store.add_sample(now, 8.0, 9.0, 10.0, 5)
        self.store.flush_fails = ws.Store.FLUSH_ROW_BY_ROW_AFTER

        def boom(*a):
            raise sqlite3.OperationalError("disk I/O error")

        self.store._write_sample = boom
        with self.assertRaises(sqlite3.OperationalError):
            self.store.flush()
        self.assertEqual(len(self.store.pending), 2)


class MonitorsTest(unittest.TestCase):
    def test_listmonitors_is_cached_and_uses_current(self):
        calls = []

        class R:
            stdout = "Monitors: 1\n 0: +*DSI-1 800/155x480/86+1920+0  DSI-1\n"

        real = ws.subprocess.run
        ws.subprocess.run = lambda args, **kw: calls.append(args) or R()
        saved = dict(ws.CFG)
        ws.CFG["geometry"] = ""
        ws.CFG["monitor"] = "DSI"
        ws.CFG["flag"] = os.path.join(tempfile.mkdtemp(), "flag")
        try:
            k = ws.Kiosk(wind=None)
            self.assertEqual(k._geometry({}), ["1920", "0", "800", "480"])
            self.assertEqual(k._geometry({}), ["1920", "0", "800", "480"])
            self.assertEqual(len(calls), 1)          # a segunda veio do cache
            self.assertEqual(calls[0], ["xrandr", "--listmonitors"])  # primeira: sondagem completa
            k.mon_t -= 10                            # cache vencido
            k._geometry({})
            self.assertEqual(calls[1], ["xrandr", "--current", "--listmonitors"])
        finally:
            ws.subprocess.run = real
            ws.CFG.clear()
            ws.CFG.update(saved)


class StreamWatchTest(unittest.TestCase):
    def test_reopens_after_2_min_without_stream_at_most_3_times(self):
        saved = dict(ws.CFG)
        ws.CFG["flag"] = os.path.join(tempfile.mkdtemp(), "flag")
        try:
            k = ws.Kiosk(wind=None)
            opened = []
            k._kill = lambda: None
            k._wake_x = lambda: None
            k._launch = lambda: opened.append(1)
            now = 10000.0
            k.launch_mono = now - 60
            self.assertFalse(k._check_stream(now))       # recem aberto
            k.launch_mono = now - 600
            k.stream_t = now - 30
            self.assertFalse(k._check_stream(now))       # fluxo chegando
            k.stream_t = now - 200
            for i in range(5):
                k._check_stream(now + i)
            self.assertEqual(len(opened), 3)             # pausa depois da 3a
            self.assertTrue(k._check_stream(now + 1900))  # 30 min depois volta a valer
        finally:
            ws.CFG.clear()
            ws.CFG.update(saved)

    def test_wall_clock_jump_does_not_reopen(self):
        saved = dict(ws.CFG)
        ws.CFG["flag"] = os.path.join(tempfile.mkdtemp(), "flag")
        real_time = ws.time.time
        try:
            k = ws.Kiosk(wind=None)
            opened = []
            k._kill = lambda: None
            k._wake_x = lambda: None
            k._launch = lambda: opened.append(1)
            k.launch_mono = ws.time.monotonic() - 300
            k.stream_seen()                              # fluxo chegando agora
            ws.time.time = lambda: real_time() + 600     # chrony adianta o relogio 10 min
            self.assertFalse(k._check_stream())
            self.assertEqual(opened, [])
        finally:
            ws.time.time = real_time
            ws.CFG.clear()
            ws.CFG.update(saved)


if __name__ == "__main__":
    unittest.main()
