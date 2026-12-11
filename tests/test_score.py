import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gpsq import build, score  # noqa: E402

BASE = 1794441600.0  # 2026-11-12T00:00Z


def details(nacp, version=2, lost=False, typ="adsb_icao"):
    d = {"type": typ, "nac_p": nacp, "version": version, "sil": 3,
         "nic": 8 if nacp is not None and nacp >= 8 else 0}
    if lost:
        d["gpsOkBefore"] = 1794441000.0
    return d


def flight(hex_id, lat, lon, start, seconds, nacp, step=5.0, alt=30000,
           typ="adsb_icao", version=2, lost=False, every=4):
    """A trace flying north from (lat, lon) for `seconds`, all one NACp."""
    pts = []
    t = start
    k = 0
    while t < start + seconds:
        d = details(nacp, version, lost, typ) if k % every == 0 else None
        pts.append([t, lat + (t - start) * 0.0001, lon, alt, 450.0, 0.0, 0,
                    0, d, typ, alt, 0, None, None])
        t += step
        k += 1
    return {"icao": hex_id, "timestamp": BASE, "trace": pts}


def squares(*traces):
    tally = score.Tally()
    for tr in traces:
        tally.add(score.read_trace(tr))
    return {(s[0], s[1]): s for s in tally.squares()}, tally


class ScoreTest(unittest.TestCase):

    def test_cells_and_levels(self):
        self.assertEqual(score.cell_of(54.2, 23.7), (108, 47))
        self.assertEqual(score.cell_of(-0.1, -0.1), (-1, -1))
        self.assertEqual(score.percent_bad(100, 1), 0.0)
        self.assertEqual(score.level(score.percent_bad(100, 3)), "medium")
        self.assertEqual(score.level(score.percent_bad(10, 3)), "high")
        self.assertEqual(score.level(1.9), "low")

    def test_parked_aircraft_dont_count(self):
        parked = flight("a00001", 40.6, -73.8, 0, 1800, 0, alt="ground")
        sq, tally = squares(parked)
        self.assertEqual(tally.aircraft, 0)
        self.assertEqual(sq, {})

    def test_sustained_jamming_is_bad_with_hours(self):
        jam = [flight("b%05d" % k, 54.1, 21.1, 3600 * 13, 600, 0)
               for k in range(4)]
        ok = [flight("c%05d" % k, 54.1, 21.1, 3600 * 13, 600, 9)
              for k in range(2)]
        sq, _ = squares(*(jam + ok))
        s = sq[score.cell_of(54.1, 21.1)]
        self.assertEqual(s[2], 6)
        self.assertEqual(s[3], 4)
        self.assertEqual(s[4], 1 << 13)
        self.assertEqual(score.level(score.percent_bad(s[2], s[3])), "high")

    def test_one_stray_report_is_not_bad(self):
        blip = flight("d00001", 30.1, -97.1, 0, 600, 9)
        # one degraded report, 5 s
        blip["trace"][10][8] = details(0)
        blip["trace"][11][8] = details(9)
        others = [flight("e%05d" % k, 30.1, -97.1, 0, 600, 9)
                  for k in range(3)]
        sq, _ = squares(blip, *others)
        self.assertEqual(sq[score.cell_of(30.1, -97.1)][3], 0)

    def test_chronic_fault_alone_is_left_out(self):
        faulty = flight("f00001", 35.7, 139.8, 0, 3600, 0, step=10)
        others = [flight("g%05d" % k, 35.7, 139.8, 0, 900, 10)
                  for k in range(3)]
        sq, tally = squares(faulty, *others)
        self.assertEqual(tally.chronic, 1)
        for s in sq.values():
            self.assertEqual(s[3], 0, s)

    def test_chronic_counts_where_others_are_jammed(self):
        stuck = flight("h00001", 54.1, 21.1, 0, 3600, 0, step=10)
        jam = [flight("i%05d" % k, 54.1, 21.1, 0, 600, 0) for k in range(2)]
        ok = [flight("j%05d" % k, 54.1, 21.1, 0, 600, 10) for k in range(3)]
        sq, _ = squares(stuck, *(jam + ok))
        s = sq[score.cell_of(54.1, 21.1)]
        self.assertEqual(s[3], 3)
        self.assertEqual(s[2], 6)

    def test_version_zero_tisb_and_stale_quality_ignored(self):
        v0 = flight("k00001", 10.1, 10.1, 0, 600, 0, version=0)
        tisb = flight("k00002", 10.1, 10.1, 0, 600, 0, typ="tisb_icao")
        stale = flight("k00003", 10.1, 10.1, 0, 900, 0, every=1000)
        sq, tally = squares(v0, tisb, stale)
        # stale: only its first 120 s count; the others nothing
        self.assertEqual(tally.aircraft, 1)

    def test_mlat_after_gps_loss_counts_as_bad(self):
        # GPS lost: positions now from MLAT; the aircraft's own messages
        # carry gpsOkBefore. Two such aircraft at once corroborate.
        lost = []
        for k in range(2):
            tr = flight("l%05d" % k, 33.1, 35.1, 0, 600, None, typ="mlat",
                        lost=True)
            for p in tr["trace"]:
                if p[8]:
                    p[8]["type"] = "adsb_icao"
            lost.append(tr)
        ok = [flight("m%05d" % k, 33.1, 35.1, 0, 600, 10) for k in range(3)]
        sq, _ = squares(*(lost + ok))
        self.assertEqual(sq[score.cell_of(33.1, 35.1)][3], 2)

    def test_takeoff_warm_up_is_forgiven(self):
        # Parked, then airborne with NACp 0 for 3 minutes, then good.
        pts = []
        for k in range(20):
            pts.append([k * 5.0, 33.43, -112.0, "ground", 0, 0, 0, 0,
                        details(0) if k % 4 == 0 else None, "adsb_icao",
                        None, None, None, None])
        t = 100.0
        for k in range(36):  # 180 s degraded in the climb
            pts.append([t, 33.43 + k * 0.001, -112.0, 1500 + k * 100, 150,
                        0, 0, 0, details(0) if k % 4 == 0 else None,
                        "adsb_icao", None, None, None, None])
            t += 5
        for k in range(60):  # then good
            pts.append([t, 33.47 + k * 0.001, -112.0, 5000, 250, 0, 0, 0,
                        details(10) if k % 4 == 0 else None, "adsb_icao",
                        None, None, None, None])
            t += 5
        climb = {"icao": "p00001", "timestamp": BASE, "trace": pts}
        others = [flight("q%05d" % k, 33.43, -112.0, 0, 600, 10)
                  for k in range(3)]
        sq, _ = squares(climb, *others)
        self.assertEqual(sq[score.cell_of(33.43, -112.0)][3], 0)
        # The same climb inside a jammed area: degraded long after
        # take-off (no good report) is counted once the grace ends.
        long_jam = flight("r00001", 54.1, 21.1, 0, 1500, 0, alt=900)
        passing = flight("r00002", 54.1, 21.1, 0, 600, 0)
        sq2, _ = squares(long_jam, passing, *[flight(
            "s%05d" % k, 54.1, 21.1, 0, 600, 10) for k in range(3)])
        self.assertEqual(sq2[score.cell_of(54.1, 21.1)][3], 2)

    def test_tisb_rebroadcast_quality_is_ignored(self):
        # A light aircraft's own ADS-B is good; TIS-B copies say NACp 0.
        tr = flight("t00001", 32.9, -97.0, 0, 900, 10, alt=2000)
        for k, p in enumerate(tr["trace"]):
            if k % 4 == 2:
                p[8] = details(0, typ="tisb_icao")
        others = [flight("u%05d" % k, 32.9, -97.0, 0, 600, 10)
                  for k in range(3)]
        sq, _ = squares(tr, *others)
        self.assertEqual(sq[score.cell_of(32.9, -97.0)][3], 0)

    def test_lone_faulty_receiver_is_not_corroborated(self):
        # One aircraft bad at 09Z, another at 15Z: not the same event.
        a = flight("v00001", 32.9, -97.0, 9 * 3600, 900, 0)
        b = flight("v00002", 32.9, -97.0, 15 * 3600, 900, 0)
        ok = [flight("w%05d" % k, 32.9, -97.0, 0, 600, 10) for k in range(3)]
        sq, _ = squares(a, b, *ok)
        self.assertEqual(sq[score.cell_of(32.9, -97.0)][3], 0)
        # Within an hour of each other: corroborated.
        c = flight("v00003", 32.9, -97.0, 10 * 3600, 900, 0)
        sq, _ = squares(a, c, *ok)
        self.assertEqual(sq[score.cell_of(32.9, -97.0)][3], 2)

    def test_equipment_quirks_are_not_jamming(self):
        self.assertFalse(score.degraded(0, False, 9))   # NACp 0, NIC 9
        self.assertTrue(score.degraded(0, False, 0))
        self.assertTrue(score.degraded(5, False, None))
        self.assertTrue(score.degraded(None, True, 9))  # GPS lost
        self.assertFalse(score.degraded(9, False, 0))
        # SIL 0 (uncertified source): not used at all.
        tr = flight("x00001", 32.9, -97.0, 0, 900, 0)
        for p in tr["trace"]:
            if p[8]:
                p[8]["sil"] = 0
        self.assertIsNone(score.read_trace(tr))

    def test_garbage_is_skipped(self):
        self.assertIsNone(score.read_trace({"icao": 5}))
        self.assertIsNone(score.read_trace([]))
        self.assertIsNone(build.parse(b"\x1f\x8bnot gzip"))
        self.assertIsNone(build.parse(b"{"))
        bad = flight("n00001", 95.0, 10.0, 0, 600, 9)
        self.assertIsNone(score.read_trace(bad))

    def test_document_shape(self):
        doc = build.document("2026-11-12", [(108, 42, 6, 4, 8192)],
                             {"aircraft": 6})
        txt = json.dumps(doc)
        back = json.loads(txt)
        self.assertEqual(back["format"], "s2-gps-quality/1")
        self.assertEqual(back["license"], "ODbL 1.0")
        self.assertEqual(back["squares"][0], [108, 42, 6, 4, 8192])


if __name__ == "__main__":
    unittest.main()
