# GPS quality, daily

Where aircraft **in the air** reported degraded GPS yesterday, worldwide,
in 0.5-degree squares (about 30 NM). One small file, rebuilt every day
from open flight-tracking data: [`data/latest.json.gz`](data/latest.json.gz)
(also as plain [`data/latest.json`](data/latest.json)). The last 30 days
are kept as `data/YYYY-MM-DD.json.gz`.

Made by S2Underground for TFR-TAK (ATAK plugin), which downloads the same
file on every device: no position or map area is ever sent.

Degraded GPS reports from many aircraft in one place usually mean jamming
or spoofing, but not always (military tests, faulty avionics). It is
measured at altitude: on the ground the effect is usually smaller.

## Where the data comes from

[adsb.lol](https://www.adsb.lol/docs/open-data/historical) publishes one
day of the whole sky every day (the readsb "globe history", about 4 GB),
from volunteer receivers, under the Open Database License (ODbL 1.0). The
archive is streamed and only the aircraft tracks are read; nothing is
stored.

## Method

Each rule, and why it is there (tuned on the full Nov 12, 2026 archive):

| Step | Rule | Why |
| --- | --- | --- |
| Positions | The aircraft's own ADS-B (incl. ADS-R and non-transponder ADS-B) or MLAT positions. No TIS-B or "other". | TIS-B is radar-derived and says nothing about the aircraft's GPS. MLAT is kept because it takes over when an aircraft loses GPS. |
| In the air only | Points whose altitude is "ground" (or missing) are skipped. | Parked aircraft often report accuracy 0 while their GPS starts up. Without this rule every large airport looks jammed (a public daily map built without it shows Los Angeles 43 %, Chicago 27 %, New York 17 % "high" on Nov 12, 2026). |
| Accuracy | From the latest full report the aircraft itself sent (ADS-B/ADS-R), at most 120 s old; ADS-B version 1 or 2 only. | TIS-B rebroadcasts of light aircraft (radar tracks sent back up) carry NACp 0; read as the aircraft's GPS they made Phoenix, Dallas and LA look degraded. Version 0 has no real accuracy field. |
| Certified sources | Reports whose source integrity (SIL) is below 2 are not used. | Uncertified GPS installs were degraded more often than not on Nov 12, 2026 (219 of 306 reports); compliant ones (SIL 3) 216 of 140,685. |
| Degraded | NACp below 8 (position error over 93 m) **and** NIC below 7, or the receiver's `gpsOkBefore` flag (the aircraft's GPS position was lost). | The ADS-B Out rule (14 CFR 91.227) requires NACp 8 and NIC 7 or better; jamming drops both together. NACp 0 with a normal NIC is an equipment quirk seen on training aircraft. |
| Take-off grace | After take-off (or a track starting below 3,000 ft), degraded reports don't count until the first good one, for up to 10 minutes. | Receivers still acquiring GPS in the climb. |
| Sustained | An aircraft is bad in a square only after 30 s of degraded reports there; good if it had good time there. | One stray report is not interference. |
| Corroborated | An aircraft counts as bad in a square only if another aircraft was bad there within an hour. An aircraft degraded for 90 % of at least 30 minutes in the air ("chronic") needs a corroborating aircraft that is not chronic. Uncorroborated aircraft count as good if they also had good time there. | Jamming degrades every aircraft passing through at the same time; a faulty receiver only its own. |
| Score | `100 × (bad − 1) / aircraft` per square over the day; 2–10 % medium, over 10 % high; at least 3 aircraft. | [gpsjam.org](https://gpsjam.org/faq)'s formula and bands (one bad aircraft forgiven per square), so the colours mean the same as there. |
| Hours | For each square, the UTC hours in which counted aircraft were degraded. | Many interference events are scheduled (tests, exercises). |

Every square with at least 3 aircraft is listed, good ones too, so "no
interference seen" and "no data" can be told apart.

## Checked against Nov 12, 2026

| | This method | GPSJam (same day) | A daily map without the ground/TIS-B/NIC rules |
| --- | --- | --- | --- |
| Squares medium / high, whole world | 314 / 129 | | 1096 / 1045 |
| Continental US | 24 / 1 | 19 / 1 | 191 / 55 |
| Western Europe | 0 / 0 | 0 / 0 | 53 / 0 |
| Baltic | 54 / 45 | 76 / 66 | 46 / 344 |
| Persian Gulf | 47 / 7 | 68 / 33 | 49 / 65 |
| Busiest US airports (LAX, ORD, JFK, DFW, DEN, PHX, ATL) | 0 to 0.3 % | low | 14 to 43 % "high" |
| Gdansk / Kaliningrad / Dubai | 32 % / 50 % / 15 % | | |

Where GPSJam shows more, it is mostly where adsb.lol has fewer receivers
(Russia, Central Asia, Afghanistan/Pakistan): no data here, not a
different verdict. 54,037 aircraft were usable; the run took 3 minutes.

## Output

```json
{
  "format": "s2-gps-quality/1",
  "date": "2026-11-12",
  "cell_deg": 0.5,
  "columns": ["i", "j", "aircraft", "bad", "hours"],
  "squares": [[108, 42, 126, 120, 16777215], ...],
  "method": {...}, "stats": {...},
  "source": "...", "license": "ODbL 1.0", "attribution": "..."
}
```

Square `i, j` spans latitude `i × 0.5` to `(i + 1) × 0.5` and longitude
`j × 0.5` to `(j + 1) × 0.5`. `hours`: bit `h` is set when a counted
aircraft was degraded there in UTC hour `h`.

## Run it

```
python3 -m unittest discover -s tests
curl -sSL <archive part .aa> <part .ab> | python3 -m gpsq.build 2026-11-12 data
```

Python 3.9 or later, standard library only. The daily run is
[`.github/workflows/daily.yml`](.github/workflows/daily.yml): it finds
the newest archive with `git ls-remote`, streams its parts, runs the tests
first, and commits the result.

## Licence

Data: a derived database of adsb.lol data, under the **Open Database
License (ODbL 1.0)**: free to use, share and adapt, with attribution
("Contains data from adsb.lol, processed by S2Underground
gps-quality-daily"), and shared alike.
