"""Builds the daily file from adsb.lol's archive, read as a tar stream.

    curl -sSL <part .aa> <part .ab> ... | python3 -m gpsq.build 2026-11-12 data

Reads only the aircraft traces (traces/**/trace_full_*.json, gzip) and
never stores the archive. Writes data/<date>.json.gz and
data/latest.json.gz (and .json for people who want to read it).
"""

import datetime
import gzip
import io
import json
import multiprocessing
import os
import sys
import tarfile
import time

from . import score

FORMAT = "s2-gps-quality/1"
SOURCE = ("adsb.lol open data: one day of the whole sky from volunteer "
          "receivers (globe_history, readsb-prod-0), "
          "https://www.adsb.lol/docs/open-data/historical")
LICENSE = "ODbL 1.0"
ATTRIBUTION = ("Contains data from adsb.lol (ODbL 1.0). Processed by "
               "S2Underground gps-quality-daily.")
MAX_TRACE_BYTES = 64 * 1024 * 1024


def parse(raw):
    """One trace file's bytes -> AircraftDay or None (never raises)."""
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return score.read_trace(json.loads(raw))
    except (ValueError, OSError, EOFError, RecursionError):
        return None


def traces(stream, stats):
    """Raw bytes of every trace file in a tar stream."""
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for m in tar:
            if not m.isfile():
                continue
            name = m.name
            if "/traces/" not in "/" + name.lstrip("./") \
                    and not name.lstrip("./").startswith("traces/"):
                continue
            stats["files"] += 1
            if m.size > MAX_TRACE_BYTES:
                stats["too_big"] += 1
                continue
            f = tar.extractfile(m)
            if f is not None:
                yield f.read()


def run(stream, date, workers=None, keep=None):
    """keep: optional list that receives every AircraftDay (for tuning)."""
    stats = {"files": 0, "too_big": 0, "no_usable_reports": 0}
    tally = score.Tally()
    if keep is not None:
        add = tally.add

        def tally_add(day):
            if day is not None:
                keep.append(day)
            add(day)
        tally.add = tally_add
    t0 = time.time()
    workers = workers or max(1, (os.cpu_count() or 2))
    if workers == 1:
        for raw in traces(stream, stats):
            day = parse(raw)
            if day is None:
                stats["no_usable_reports"] += 1
            tally.add(day)
    else:
        with multiprocessing.Pool(workers) as pool:
            for day in pool.imap_unordered(parse, traces(stream, stats),
                                           chunksize=16):
                if day is None:
                    stats["no_usable_reports"] += 1
                tally.add(day)
    squares = tally.squares()
    stats.update({
        "aircraft": tally.aircraft,
        "chronic_aircraft": tally.chronic,
        "squares": len(squares),
        "squares_medium": sum(1 for s in squares if score.level(
            score.percent_bad(s[2], s[3])) == "medium"),
        "squares_high": sum(1 for s in squares if score.level(
            score.percent_bad(s[2], s[3])) == "high"),
        "seconds": round(time.time() - t0),
    })
    return document(date, squares, stats)


def document(date, squares, stats):
    return {
        "format": FORMAT,
        "date": date,
        "generated": datetime.datetime.now(datetime.timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cell_deg": score.CELL_DEG,
        "columns": ["i", "j", "aircraft", "bad", "hours"],
        "about_columns": (
            "Square i, j spans latitude i*cell_deg to (i+1)*cell_deg and "
            "longitude j*cell_deg to (j+1)*cell_deg. aircraft: in the air "
            "there with usable reports; bad: of those, degraded for 30 s "
            "or more; hours: bit h set if a counted aircraft was degraded "
            "there in UTC hour h. Percent bad = 100*(bad-1)/aircraft."),
        "method": {
            "positions": sorted(score.POSITION_TYPES),
            "airborne_only": True,
            "adsb_versions": sorted(score.VERSIONS),
            "degraded": "NACp < %d or gpsOkBefore" % score.NACP_GOOD,
            "quality_max_age_s": score.QUALITY_MAX_AGE_S,
            "bad_min_s": score.BAD_MIN_S,
            "chronic": "degraded >= %d%% of >= %d s airborne: counted only "
                       "where another aircraft was also bad" % (
                           round(score.CHRONIC_FRACTION * 100),
                           score.CHRONIC_MIN_S),
            "min_aircraft": score.MIN_AIRCRAFT,
            "levels": "percent = 100*(bad-1)/aircraft; medium %g-%g, high "
                      "over %g (gpsjam.org)" % (score.MEDIUM_PERCENT,
                                                score.HIGH_PERCENT,
                                                score.HIGH_PERCENT),
            "meaning": "Aircraft reported low GPS accuracy. Jamming or "
                       "spoofing is the usual cause, not the only one.",
        },
        "source": SOURCE,
        "license": LICENSE,
        "attribution": ATTRIBUTION,
        "stats": stats,
        "squares": [list(s) for s in squares],
    }


def write(doc, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    body = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(body, compresslevel=9, mtime=0)
    files = [(doc["date"] + ".json.gz", gz)]
    # "latest" only moves forward (rebuilding an old day leaves it alone).
    newest = ""
    try:
        with open(os.path.join(out_dir, "latest.json"), "rb") as f:
            newest = json.loads(f.read()).get("date", "")
    except (OSError, ValueError, AttributeError):
        pass
    if doc["date"] >= newest:
        files += [("latest.json.gz", gz), ("latest.json", body)]
    for name, data in files:
        tmp = os.path.join(out_dir, name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(out_dir, name))


def main(argv):
    if len(argv) != 3 or len(argv[1]) != 10:
        print(__doc__, file=sys.stderr)
        return 2
    datetime.date.fromisoformat(argv[1])
    stream = io.BufferedReader(sys.stdin.buffer, buffer_size=1 << 20)
    dump = os.environ.get("GPSQ_DUMP")  # tuning only: save aircraft days
    keep = [] if dump else None
    doc = run(stream, argv[1], keep=keep)
    if dump:
        import pickle
        os.makedirs(os.path.dirname(os.path.abspath(dump)), exist_ok=True)
        with open(dump, "wb") as f:
            pickle.dump([(d.hex, d.good_s, d.bad_s, d.cells) for d in keep],
                        f, protocol=4)
    st = doc["stats"]
    if st["aircraft"] < 1000:
        print("too few aircraft (%d): archive incomplete?" % st["aircraft"],
              file=sys.stderr)
        return 1
    write(doc, argv[2])
    print(json.dumps(st), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
