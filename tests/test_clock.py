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

    def __init__(self, ok=False, verified=False):
        self.ok = ok
        self.verified = verified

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
        self.assertTrue(g.verified)
        os.remove(path)
        self.assertTrue(g.ready())  # pronto fica pronto

    def test_kernel_check_is_throttled(self):
        calls = []
        g = ws.ClockGate("", True, check=lambda: calls.append(1) or False)
        self.assertFalse(g.ready())
        self.assertFalse(g.ready())
        self.assertEqual(len(calls), 1)  # a segunda veio antes de CHECK_S
        g.check = lambda: True
        g._next = 0
        self.assertTrue(g.ready())
        self.assertTrue(g.verified)

    def test_unknown_kernel_state_is_ready_but_not_verified(self):
        g = ws.ClockGate("", True, check=lambda: None)   # fora do Linux ou adjtimex falhou
        self.assertTrue(g.ready())
        self.assertFalse(g.verified)

    def test_wait_off_is_always_ready(self):
        g = ws.ClockGate("/nao/existe", False, check=lambda: False)
        self.assertTrue(g.ready())
        self.assertFalse(g.verified)

    def test_kernel_status_like_systemd(self):
        self.assertTrue(ws.kernel_sync_ok(0, 211254))           # o Pi com chrony: 0,2 s
        self.assertTrue(ws.kernel_sync_ok(5, 211254))           # TIME_ERROR/STA_UNSYNC nao contam (rtcsync)
        self.assertFalse(ws.kernel_sync_ok(0, 16000000))        # boot sem NTP, ou depois de date -s
        self.assertFalse(ws.kernel_sync_ok(-1, 0))

    def test_outside_linux_cannot_tell(self):
        real = ws.sys.platform
        ws.sys.platform = "win32"
        try:
            self.assertIsNone(ws.kernel_clock_synced())
        finally:
            ws.sys.platform = real

    @unittest.skipUnless(sys.platform.startswith("linux"), "adjtimex so existe no Linux")
    def test_adjtimex_answers(self):
        self.assertIn(ws.kernel_clock_synced(), (True, False))

    def test_monotonic_counts_suspend_on_linux(self):
        if sys.platform.startswith("linux") and hasattr(time, "CLOCK_BOOTTIME"):
            self.assertLess(abs(ws.mono() - time.clock_gettime(time.CLOCK_BOOTTIME)), 1)
        else:
            self.assertLess(abs(ws.mono() - time.monotonic()), 1)
        t, off = ws.wall_now()
        self.assertLess(abs(t - off - ws.mono()), 1)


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

    def test_backward_ts_refused(self):
        self.gate.ok = True
        t = 2000000
        self.store.add_sample(t, 8.0, 9.0, 10.0, 5)
        self.assertEqual(self.store.flush(), 1)
        self.store.add_sample(t - 3600, 30.0, 40.0, 10.0, 5)   # relogio 1 h atrasado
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

    def test_same_ts_is_merged_not_lost(self):
        self.gate.ok = True
        t = 2000000
        self.store.add_sample(t, 8.0, 9.0, 10.0, 5)
        self.store.flush()
        self.store.add_sample(t, 11.0, 14.0, 30.0, 15)         # outro pedaco do mesmo bloco
        self.store.flush()
        c = sqlite3.connect(self.path)
        mean, gust, angle, n = c.execute("SELECT mean, gust, angle, n FROM samples WHERE ts=?", (t,)).fetchone()
        dn, msum, dg, secs = c.execute("SELECT n, mean_sum, gust, secs FROM days").fetchone()
        c.close()
        self.assertEqual(n, 20)
        self.assertAlmostEqual(mean, 10.25)                    # (8*5 + 11*15) / 20
        self.assertEqual(gust, 14.0)
        self.assertTrue(10.0 < angle < 30.0)
        self.assertEqual((dn, secs, dg), (1, 5, 14.0))         # continua um bloco no resumo
        self.assertAlmostEqual(msum, 10.25)

    def test_step_of_3_s_keeps_both_pieces(self):
        # bloco que comecou antes de um passo de +3 s: corrigido para o bloco seguinte, que
        # tambem chega depois do passo; os dois viram um so (antes, um deles se perdia)
        self.store.add_sample(1000000, 8.0, 9.0, 10.0, 4, off=0.0)
        self.off = 3.0
        self.gate.ok = True
        self.store.add_sample(1000005, 9.0, 10.0, 10.0, 6, off=3.0)
        self.assertEqual(self.store.flush(), 2)
        c = sqlite3.connect(self.path)
        rows = c.execute("SELECT ts, n FROM samples").fetchall()
        c.close()
        self.assertEqual(rows, [(1000005, 10)])

    def test_future_rows_do_not_block_and_are_moved(self):
        now = int(time.time()) // 5 * 5
        old = ws.Store(self.path)                             # gravadas com o relogio adiantado
        old.add_sample(now - 600, 5.0, 6.0, 0.0, 5)
        old.add_sample(now + 86400, 20.0, 30.0, 0.0, 5)        # +1 dia
        old.add_sample(now + 86405, 20.0, 31.0, 0.0, 5)
        old.flush()
        old.db.close()
        for _ in range(2):                                     # e continua depois de reiniciar
            st = ws.Store(self.path, clock=FakeGate(True, verified=True))
            st.add_sample(now, 7.0, 8.0, 0.0, 5)
            st.add_sample(now + ws.FUTURE_S + 60, 7.0, 8.0, 0.0, 5)   # no futuro: recusada
            self.assertEqual(st.flush(), 1)
            now += 5
            st.db.close()
        c = sqlite3.connect(self.path)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 3)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM samples_future").fetchone()[0], 2)
        tomorrow = ws.datetime.datetime.fromtimestamp(now + 86400).strftime("%Y-%m-%d")
        self.assertIsNone(c.execute("SELECT day FROM days WHERE day=?", (tomorrow,)).fetchone())
        self.assertEqual(c.execute("SELECT COUNT(*) FROM days_future").fetchone()[0], 1)
        c.close()

    def test_future_row_blocks_only_without_a_verified_clock(self):
        now = int(time.time()) // 5 * 5
        self.gate.ok = True                                    # pronto, mas sem fonte de verdade
        self.store.add_sample(now + 86400, 20.0, 30.0, 0.0, 5)
        self.store.flush()
        self.store.add_sample(now, 7.0, 8.0, 0.0, 5)
        self.assertEqual(self.store.flush(), 0)                # custo documentado (WS_CLOCK_WAIT=0)

    def test_today_summary_recounted_without_future_rows(self):
        now = int(time.time())
        mid = ws.local_midnight(now)
        if now + ws.FUTURE_S + 60 >= mid + 86400 - 10 or now - 60 < mid:
            self.skipTest("perto da meia-noite")
        old = ws.Store(self.path)
        old.add_sample(now - 60, 5.0, 6.0, 0.0, 5, (1.0, 2.0))
        old.add_sample(now + ws.FUTURE_S + 60, 20.0, 30.0, 0.0, 5)   # hoje, mas no futuro
        old.flush()
        old.db.close()
        st = ws.Store(self.path, clock=FakeGate(True, verified=True))
        st.flush()
        n, msum, gust, gts = st.db.execute("SELECT n, mean_sum, gust, gust_ts FROM days").fetchone()
        st.db.close()
        self.assertEqual((n, msum, gust, gts), (1, 5.0, 6.0, now - 60))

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

    def test_clock_ahead_and_back_in_the_same_process(self):
        # o relogio confiavel adianta 1 dia, grava, e volta: os blocos falsos saem no flush
        # seguinte (e nao so no primeiro do processo), e 1 dia depois os reais nao se juntam a eles
        real_time = ws.time.time
        now = int(real_time()) // 5 * 5
        st = ws.Store(os.path.join(self.dir, "a.db"), clock=FakeGate(True, verified=True))
        try:
            st.add_sample(now - 5, 3.0, 4.0, 0.0, 5)
            st.flush()                                   # primeira conferencia: nada no futuro
            ws.time.time = lambda: real_time() + 86400   # relogio adiantado (e "confiavel")
            st.add_sample(now + 86400, 20.0, 30.0, 0.0, 5)
            st.flush()
            ws.time.time = real_time                     # voltou
            st.add_sample(now, 3.0, 4.0, 0.0, 5)
            st.flush()
            self.assertIsNone(st.db.execute("SELECT 1 FROM samples WHERE ts=?", (now + 86400,)).fetchone())
            ws.time.time = lambda: real_time() + 86400   # um dia depois, de verdade
            st.add_sample(now + 86400, 3.0, 4.0, 0.0, 5)
            st.flush()
            mean, n = st.db.execute("SELECT mean, n FROM samples WHERE ts=?", (now + 86400,)).fetchone()
            self.assertEqual((mean, n), (3.0, 5))
            day = ws.datetime.datetime.fromtimestamp(now + 86400).strftime("%Y-%m-%d")
            self.assertEqual(st.db.execute("SELECT gust FROM days WHERE day=?", (day,)).fetchone()[0], 4.0)
        finally:
            ws.time.time = real_time
            st.db.close()

    def test_second_move_keeps_the_archived_row(self):
        now = int(time.time()) // 5 * 5
        st = ws.Store(os.path.join(self.dir, "b.db"), clock=FakeGate(True, verified=True))
        try:
            for mean in (20.0, 25.0):
                st.db.execute("INSERT INTO samples(ts,mean,gust,angle,n) VALUES(?,?,?,?,?)",
                              (now + 86400, mean, 30.0, 0.0, 5))
                st.db.commit()
                st.flush()
            self.assertEqual(st.db.execute("SELECT mean FROM samples_future").fetchall(), [(20.0,)])
        finally:
            st.db.close()

    def test_merge_without_day_row_counts_one_block(self):
        self.gate.ok = True
        t = 2000000
        self.store.add_sample(t, 8.0, 9.0, 10.0, 5)
        self.store.flush()
        self.store.db.execute("DELETE FROM days")
        self.store.db.commit()
        self.store.add_sample(t, 12.0, 14.0, 10.0, 5)
        self.store.flush()
        n, msum, secs, gust = self.store.db.execute("SELECT n, mean_sum, secs, gust FROM days").fetchone()
        self.assertEqual((n, secs, gust), (1, 5, 14.0))
        self.assertAlmostEqual(msum, 10.0)

    def test_prune_with_clock_far_ahead_takes_at_most_2_days(self):
        real_time = ws.time.time
        now = int(real_time()) // 5 * 5
        st = ws.Store(os.path.join(self.dir, "c.db"), clock=FakeGate(True, verified=True))
        try:
            for d in range(9, -1, -1):                   # historico real: 10 dias, um bloco por dia
                st.add_sample(now - d * 86400, 5.0, 6.0, 0.0, 5)
            st.flush()
            self.assertEqual(st.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 10)
            ws.time.time = lambda: real_time() + 730 * 86400   # 2 anos adiantado e "confiavel"
            st.add_sample(now + 730 * 86400, 5.0, 6.0, 0.0, 5)
            st.flush()
            st.prune(365)
            left = st.db.execute("SELECT COUNT(*) FROM samples WHERE ts<=?", (now,)).fetchone()[0]
            self.assertGreaterEqual(left, 7)             # no maximo os 2 dias mais velhos por rodada
        finally:
            ws.time.time = real_time
            st.db.close()

    def test_offset_comes_from_the_sample_not_the_lock(self):
        wind = ws.Wind(self.store)
        wind.on_wind(1000000.2, 5.0, 0.1, off=-123.0)   # lido antes de esperar o lock
        self.assertEqual(wind.bucket_off, -123.0)

    def test_prune_needs_a_trusted_clock_and_a_recent_sample(self):
        now = int(time.time()) // 5 * 5
        st = ws.Store(os.path.join(self.dir, "p.db"), clock=self.gate)
        self.gate.ok = True
        st.add_sample(now - 400 * 86400, 5.0, 6.0, 0.0, 5)
        st.flush()
        count = lambda: st.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0]  # noqa: E731
        self.assertIsNone(st.prune(365))   # so ha amostra de 400 dias atras: relogio adiantado?
        self.assertEqual(count(), 1)
        st.add_sample(now - 10, 5.0, 6.0, 0.0, 5)
        st.flush()
        self.gate.ok = False
        self.assertIsNone(st.prune(365))
        self.gate.ok = True
        self.assertEqual(st.prune(365), 1)
        self.assertEqual(count(), 1)
        st.db.close()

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
        real_time, real_mono = ws.time.time, ws.mono
        clk = {"m": 1000000.0, "off": real_time() - 1000000.0 - 7200}
        ws.mono = lambda: clk["m"]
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
            ws.time.time, ws.mono = real_time, real_mono
            store.db.close()

    def test_step_mid_bucket_loses_nothing(self):
        # passo de +100,4 s no meio de um bloco: os pedacos corrigidos caem no mesmo ts e sao juntados
        real_time, real_mono = ws.time.time, ws.mono
        clk = {"m": 2000000.0, "off": float(int(real_time()) // 5 * 5) - 2000000.0 - 600}
        ws.mono = lambda: clk["m"]
        ws.time.time = lambda: clk["m"] + clk["off"]
        gate = FakeGate(False)
        store = ws.Store(os.path.join(tempfile.mkdtemp(), "wind.db"), clock=gate)
        try:
            wind = ws.Wind(store)
            fed = 0
            for step in (0.0, 100.4):
                clk["off"] += step
                if step:
                    gate.ok = True
                for _ in range(17):                     # 8,5 s de vento a 2 Hz
                    wind.on_wind(ws.time.time(), 5.0, 0.3)
                    fed += 1
                    clk["m"] += 0.5
            clk["m"] += 10
            wind.tick()
            store.flush()
            total = store.db.execute("SELECT SUM(n) FROM samples").fetchone()[0]
            self.assertEqual(total, fed)
        finally:
            ws.time.time, ws.mono = real_time, real_mono
            store.db.close()


if __name__ == "__main__":
    unittest.main()
