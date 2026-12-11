"""Where aircraft in the air reported degraded GPS, per 0.5-degree square,
over one UTC day, from adsb.lol's open daily archive (readsb traces).

Pure functions; no dependencies beyond the Python standard library.

The method, step by step (each rule and why it is there is in README.md):

1. Positions: from the aircraft's own ADS-B (or ADS-R, ADS-B without
   transponder) messages, or MLAT (which takes over when an aircraft loses
   GPS). Never TIS-B or "other" (radar-derived, no accuracy of their own).
2. In the air only: a point whose altitude is "ground" (or missing) is
   skipped. Parked aircraft often report accuracy 0 while their GPS starts.
3. Accuracy comes from the latest full report ("details") in the trace
   that came from the aircraft itself (ADS-B / ADS-R, never a TIS-B radar
   rebroadcast, which carries NACp 0), only if it is at most 120 s old and
   from ADS-B version 1 or 2.
4. Degraded: NACp below 8 (position error over 93 m) together with NIC
   below 7 (containment over 0.2 NM), or the receiver's gpsOkBefore flag
   (the aircraft's GPS position was lost). Reports from position sources
   with SIL below 2 (not rule-compliant, e.g. uncertified GPS) are not
   used: on Nov 12, 2026 they were degraded more often than not.
5. Time-weighted: each point counts for the time to the next point, at
   most 60 s. An aircraft is bad in a square only after 30 s of degraded
   reports there (one stray report doesn't count), good if it has any good
   time there and is not bad.
6. Take-off grace: right after take-off (a ground-to-air change, or a
   track that starts below 3,000 ft or after a 10-minute gap), degraded
   reports don't count until the aircraft's first good report or for 10
   minutes, whichever comes first. Many receivers are still acquiring GPS
   in the climb; without this every busy airport shows a few percent.
7. Corroboration: an aircraft counts as bad in a square only if another
   aircraft was also bad there within an hour. Jamming degrades every
   aircraft passing through at the same time; a faulty receiver only its
   own. An aircraft degraded for 90 % or more of at least 30 minutes in
   the air ("chronic", probably faulty) needs a corroborating aircraft
   that is not chronic. Uncorroborated aircraft count as good if they had
   good time there, else they are left out.
8. A square's score is GPSJam's: 100 * (bad - 1) / aircraft. Medium 2-10,
   high over 10. Fewer than 3 aircraft: no verdict.
"""

import math

CELL_DEG = 0.5
NACP_GOOD = 8
NIC_GOOD = 7
MIN_SIL = 2
QUALITY_MAX_AGE_S = 120.0
POINT_MAX_S = 60.0
BAD_MIN_S = 30.0
TAKEOFF_GRACE_S = 600.0
LOW_START_FT = 3000
NEW_SEGMENT_GAP_S = 600.0
CHRONIC_FRACTION = 0.9
CHRONIC_MIN_S = 1800.0
MIN_AIRCRAFT = 3
MEDIUM_PERCENT = 2.0
HIGH_PERCENT = 10.0

POSITION_TYPES = frozenset(
    ("adsb_icao", "adsb_icao_nt", "adsr_icao", "mlat"))
VERSIONS = frozenset((1, 2))
# Accuracy is read only from the aircraft's own messages: a TIS-B (radar)
# rebroadcast of an ADS-B aircraft carries NACp 0 and must not be taken
# as the aircraft's GPS.
QUALITY_TYPES = frozenset(("adsb_icao", "adsb_icao_nt", "adsr_icao"))


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) \
        and math.isfinite(v)


def cell_of(lat, lon):
    """(i, j): the square's south and west edges are i, j * CELL_DEG."""
    return (int(math.floor(lat / CELL_DEG)), int(math.floor(lon / CELL_DEG)))


def degraded(nacp, gps_lost, nic=None):
    """GPS lost, or both accuracy (NACp) and integrity (NIC) below the
    ADS-B Out minimums. Jamming drops both together; NACp 0 with a normal
    NIC is an equipment quirk (seen on training aircraft), not jamming."""
    if gps_lost:
        return True
    if not (_finite(nacp) and nacp < NACP_GOOD):
        return False
    return not _finite(nic) or nic < NIC_GOOD


class AircraftDay:
    """One aircraft's day: per square, seconds good and bad, bad hours."""

    __slots__ = ("hex", "cells", "good_s", "bad_s")

    def __init__(self, hex_id):
        self.hex = hex_id
        self.cells = {}  # (i, j) -> [good_s, bad_s, hours_mask]
        self.good_s = 0.0
        self.bad_s = 0.0

    def chronic(self):
        total = self.good_s + self.bad_s
        return total >= CHRONIC_MIN_S and self.bad_s >= CHRONIC_FRACTION * total


def read_trace(trace):
    """An AircraftDay from one readsb trace object, or None if unusable.

    Trace points: [seconds after "timestamp", lat, lon, altitude or
    "ground", ground speed, track, flags, vertical rate, details or null,
    position type, ...] (readsb README-json.md).
    """
    if not isinstance(trace, dict):
        return None
    hex_id = trace.get("icao")
    points = trace.get("trace")
    base = trace.get("timestamp")
    if not isinstance(hex_id, str) or not isinstance(points, list) \
            or not _finite(base):
        return None
    day = AircraftDay(hex_id.lower())
    q_time = q_nacp = q_version = q_nic = None
    q_lost = False
    leg_start = None      # time the current flight leg started
    leg_good = False      # a good report seen since then
    last_t = None
    on_ground = None      # previous point was on the ground
    n = len(points)
    for k in range(n):
        p = points[k]
        if not isinstance(p, list) or len(p) < 10:
            continue
        t, lat, lon, alt = p[0], p[1], p[2], p[3]
        if not _finite(t):
            continue
        d = p[8]
        if isinstance(d, dict) and d.get("type") in QUALITY_TYPES:
            sil = d.get("sil")
            if _finite(sil) and sil < MIN_SIL:
                # Non-compliant position source: its accuracy can't be
                # trusted either way.
                q_time = None
            else:
                q_time = t
                q_nacp = d.get("nac_p")
                q_nic = d.get("nic")
                q_version = d.get("version")
                q_lost = d.get("gpsOkBefore") is not None
        gap = last_t is None or t - last_t > NEW_SEGMENT_GAP_S
        last_t = t
        if alt == "ground":
            on_ground = True
            leg_start = None
            continue
        if not _finite(alt):  # unknown altitude
            continue
        if on_ground or gap and alt < LOW_START_FT:
            leg_start, leg_good = t, False  # take-off (or track starts low)
        elif gap:
            leg_start, leg_good = None, True  # first seen at altitude
        on_ground = False
        if not (_finite(lat) and _finite(lon)) or not (-90 <= lat <= 90) \
                or not (-180 <= lon <= 180):
            continue
        if p[9] not in POSITION_TYPES:
            continue
        if q_time is None or t - q_time > QUALITY_MAX_AGE_S \
                or q_version not in VERSIONS:
            continue
        if not _finite(q_nacp) and not q_lost:
            continue
        # This point stands for the time until the next one (capped).
        dt = POINT_MAX_S
        if k + 1 < n and isinstance(points[k + 1], list) \
                and _finite(points[k + 1][0]):
            dt = min(POINT_MAX_S, max(0.0, points[k + 1][0] - t))
        if dt <= 0:
            dt = 1.0
        bad = degraded(q_nacp, q_lost, q_nic)
        if not bad:
            leg_good = True
        elif not leg_good and leg_start is not None \
                and t - leg_start <= TAKEOFF_GRACE_S:
            continue  # still acquiring GPS after take-off
        key = cell_of(lat, lon)
        c = day.cells.get(key)
        if c is None:
            c = day.cells[key] = [0.0, 0.0, 0]
        if bad:
            c[1] += dt
            day.bad_s += dt
            hour = int(((base + t) % 86400) // 3600)
            c[2] |= 1 << hour
        else:
            c[0] += dt
            day.good_s += dt
    return day if day.cells else None


def _spread(mask):
    """Hours mask widened by one hour each way (wrapping at midnight)."""
    return (mask | (mask << 1) | (mask >> 1) | ((mask & 1) << 23)
            | ((mask >> 23) & 1)) & 0xFFFFFF


class Tally:
    """Adds up aircraft days into squares.

    A bad aircraft counts as bad in a square only if another aircraft was
    also bad there within an hour (corroboration): jamming degrades every
    aircraft passing through at the same time, a faulty receiver only its
    own. A chronic aircraft needs a corroborating aircraft that is not
    chronic. Uncorroborated bad aircraft still count as aircraft (good)
    when they also had good time there, else they are left out.
    """

    def __init__(self):
        # (i, j) -> [aircraft_good, [(hours, chronic, had_good), ...]]
        self.cells = {}
        self.aircraft = 0
        self.chronic = 0

    def add(self, day):
        if day is None:
            return
        self.aircraft += 1
        chronic = day.chronic()
        if chronic:
            self.chronic += 1
        for key, (good_s, bad_s, hours) in day.cells.items():
            bad = bad_s >= BAD_MIN_S
            if not bad and good_s <= 0:
                continue  # only a moment of bad reports: no information
            c = self.cells.get(key)
            if c is None:
                c = self.cells[key] = [0, []]
            if bad:
                c[1].append((hours, chronic, good_s > 0))
            else:
                c[0] += 1

    def squares(self):
        """[(i, j, aircraft, bad, hours_mask)] with at least MIN_AIRCRAFT."""
        out = []
        for key, (good, bads) in self.cells.items():
            # Per hour: how many bad aircraft, and how many not chronic.
            count = [0] * 24
            healthy = [0] * 24
            for hours, chronic, _ in bads:
                for h in range(24):
                    if hours >> h & 1:
                        count[h] += 1
                        if not chronic:
                            healthy[h] += 1
            n, b, mask = good, 0, 0
            for hours, chronic, had_good in bads:
                ok = False
                for h in range(24):
                    if not _spread(hours) >> h & 1:
                        continue
                    own = 1 if hours >> h & 1 else 0
                    others = healthy[h] if chronic else count[h] - own
                    if others > 0:
                        ok = True
                        break
                if ok:
                    n += 1
                    b += 1
                    mask |= hours
                elif had_good:
                    n += 1
            if n < MIN_AIRCRAFT:
                continue
            out.append((key[0], key[1], n, b, mask))
        out.sort()
        return out


def percent_bad(aircraft, bad):
    if aircraft <= 0:
        return 0.0
    return max(0.0, 100.0 * (bad - 1) / aircraft)


def level(percent):
    if percent > HIGH_PERCENT:
        return "high"
    if percent >= MEDIUM_PERCENT:
        return "medium"
    return "low"
