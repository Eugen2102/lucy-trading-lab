import copy
import unittest

import lucy_v11 as v


def bar(t, o=100., h=104., l=99.5, c=103.):
    return [t, o, h, l, c]


def candidate(coin="BTC"):
    return dict(coin=coin, allowed=True, reason="Freigegeben", stop=.02, target=.03)


def synthetic(n=165, boundary=900 * 500, symbols=("BTC", "ETH", "SOL")):
    start = boundary - n * v.STEP
    data = {k: [bar(start + i * v.STEP) for i in range(n)] for k in symbols}
    fc = {k: {i: ({3: .03, 6: .03, 7: .03}, .03, .03, .005) for i in range(165, n+1)} for k in symbols}
    return data, fc


class Mechanics(unittest.TestCase):
    def test_same_candle_stop_first(self):
        self.assertEqual(v.exit_at(bar(0, 100, 105, 97, 103), 98, 103, 1), (98, "Stop"))

    def test_gap_beyond_stop(self):
        self.assertEqual(v.exit_at(bar(0, 95, 96, 93, 94), 98, 103, 1), (95, "Stop (Eröffnung)"))

    def test_target_gap_conservative(self):
        self.assertEqual(v.exit_at(bar(0, 110, 115, 109, 112), 98, 103, 1), (103, "Ziel"))

    def test_hold_time_and_costs(self):
        self.assertEqual(v.exit_at(bar(0, 100, 101, 99, 100), 98, 103, 2), (None, None))
        self.assertEqual(v.exit_at(bar(0, 100, 101, 99, 100), 98, 103, 3), (100, "Zeitlimit"))
        self.assertLess(v.net_return(100, 100), -.009)
        self.assertAlmostEqual(v.net_return(100, 103), 103*v.SELL/(100*v.BUY)-1)

    def test_time_machine_reproducible(self):
        rows = [bar(i*v.STEP) for i in range(165)]
        r = v.review(rows, .03, .005, .01, "BTC", 0, True)
        self.assertEqual(r, v.review(rows, .03, .005, .01, "BTC", 0, True))
        self.assertEqual(r["blocks"], 163)
        self.assertEqual(r["replays"], 10000)
        self.assertTrue(r["allowed"])
        self.assertAlmostEqual(sum(r["simulation"][x] for x in ("stop","target","timeout")), 1.)
        self.assertFalse(v.review(rows, .001, .005, .01, "BTC", 0, False)["allowed"])
        self.assertFalse(v.review(rows[:30], .03, .005, .01, "BTC", 0, False)["allowed"])
        self.assertFalse(v.review([bar(i*v.STEP,100,100,95,96) for i in range(165)], .03,.005,.01,"BTC",0,False)["allowed"])

    def test_forecast_does_not_read_future_bars(self):
        data, fc = synthetic(170)
        a = v.plans(data, fc, 165, 0)
        data["BTC"][165:] = [bar(t,100,100,1,1) for t,*_ in data["BTC"][165:]]
        self.assertEqual(a, v.plans(data, fc, 165, 0))

    def test_portfolio_limits(self):
        a = v.fresh(0, 0)
        a["next"] = [candidate(k) for k in ("BTC", "ETH", "SOL")]
        candles = {k:bar(0,100,100.1,99.9,100) for k in ("BTC","ETH","SOL")}
        v.step(a,candles,0)
        self.assertEqual(len(a["positions"]), 2)
        self.assertEqual(a["day_entries"], 2)
        self.assertLessEqual(sum(p["budget"] for p in a["positions"].values()), 2000)
        for p in a["positions"].values():
            self.assertLessEqual(p["budget"] * -v.net_return(p["entry"], p["stop"]), 50)
        self.assertGreaterEqual(a["cash"], 0)

    def test_daily_block_no_new_positions(self):
        a=v.fresh(0,0)
        a.update(day=v.utc_day(0),day_start=10000.,cash=9700.,next=[candidate()])
        v.step(a,{"BTC":bar(0)},0)
        self.assertTrue(a["day_blocked"])
        self.assertEqual(a["orders"],0)

    def test_day_entry_limit(self):
        a=v.fresh(0,0)
        a.update(day=v.utc_day(0),day_entries=3,next=[candidate()])
        v.step(a,{"BTC":bar(0)},0)
        self.assertEqual(a["orders"],0)

    def test_update_start_and_next_step_preserve_history(self):
        t=900*500
        data,fc=synthetic(boundary=t)
        a=v.update(data,fc,None,t+1,t)
        self.assertEqual(a["path"],[10000.])
        a0=copy.deepcopy(a)
        data,fc=synthetic(167,boundary=t+1800)
        b=v.update(data,fc,a,t+1801,t+1800)
        self.assertEqual(a,a0)
        self.assertEqual(b["launch"],t+1)
        self.assertEqual(b["count"],1)
        self.assertGreater(len(b["path"]),1)
        self.assertEqual(v.update(data,fc,b,t+1802,t+1800)["orders"],b["orders"])
        bad=copy.deepcopy(data)
        bad["BTC"][4][2]=0
        with self.assertRaises(ValueError):
            v.update(bad,fc,b,t+1802,t+1800)

    def test_archive_gap_fails_closed(self):
        t=900*500
        data,fc=synthetic(boundary=t)
        a=v.update(data,fc,None,t+1,t)
        data,fc=synthetic(boundary=t+900*10)
        with self.assertRaisesRegex(ValueError,"Archivlücke"):
            v.update(data,fc,a,t+900*10+1,t+900*10)


if __name__ == "__main__":
    unittest.main()
