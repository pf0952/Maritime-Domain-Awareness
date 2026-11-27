"""Self-checks for routes.py's planning and checking pieces that need no charts. python backend/test_routes.py"""
import math

import numpy as np

import routes

# a depth band is safe, straddles or is too shallow for the depth wanted
assert routes.depth_kind(12, 20, 11) == 1
assert routes.depth_kind(9.1, 18.2, 11) == 3
assert routes.depth_kind(5, 10, 11) == 2
assert routes.depth_kind(None, None, 11) == 2

# a great circle from New York to the Lizard is shorter than the rhumb line, and bends north
gc = routes.great_circle([-74.0, 40.5], [-5.2, 49.9])
assert max(lat for _, lat in gc) > 50
assert abs(routes.rhumb_nm([0, 0], [0, 1]) - 60) < 0.1  # (a degree of latitude, near enough)

# A* goes round a wall rather than through it, and the cut keeps legs out of blocked cells
cost = np.ones((20, 20))
cost[2:20, 10] = routes.BLOCKED_COST
path = routes.astar(cost, (19, 0), (19, 19))
assert path and all(cost[p] < routes.BLOCKED_COST for p in path)
assert min(r for r, _ in path) < 2  # over the top of the wall
assert not routes.clear_line(cost, (19, 0), (19, 19))
assert routes.clear_line(cost, (0, 0), (0, 19))

# a leg's band is about twice the cross-track distance wide
line, band = routes.corridor([-74.0, 40.0], [-73.9, 40.0], 0.1, False)
wide = (band.bounds[3] - band.bounds[1]) * 60
assert math.isclose(wide, 0.2, rel_tol=0.05), wide

# dynamic UKC: Barrass squat, twice in a channel; survey doubt by zone; sinkage from roll at the bilge or pitch at the ends
assert math.isclose(routes.squat(0.8, 10, False), 0.8)
assert math.isclose(routes.squat(0.8, 10, True), 1.6)
assert routes.depth_doubt(1, 20) == ("A1", 0.7)
assert routes.depth_doubt(4, 20) == ("C", 3.0)
assert routes.depth_doubt(None, 20) == ("U", 3.0)  # (unassessed: zone C's error, the notes say so)
assert routes.sinkage(None, 32, 200) == 0
sink = routes.sinkage({"roll": 2.0, "pitch": 0.5, "heave": 0.3}, 32, 200)  # 3.72° roll at 16 m, 0.93° pitch at 100 m
assert math.isclose(sink, 0.558 + 100 * math.sin(math.radians(0.93)), rel_tol=0.01), sink
# 14 m charted (zone B: 1.28 m), +1.5 m tide, 11 m draught, 0.8 m squat, 0.5 m sinkage: 1.92 m net
assert math.isclose(routes.net_ukc(14, 1.5, 11, routes.depth_doubt(3, 14)[1], 0.8, 0.5), 1.92)

# warnings along a route: one in the corridor at the first leg it touches, one ended before she gets there left out,
# one far off left out; a firing range is a danger
leg = lambda lng: {"lng": lng, "lat": 40.0, "leg": {"speed": 10}}
route_ = {"waypoints": [leg(-74.0), leg(-73.0), leg(-72.0)], "departure": 0, "xtd": 0.1}
box = lambda lng, lat: [[lng - 0.01, lat - 0.01], [lng + 0.01, lat - 0.01], [lng + 0.01, lat + 0.01], [lng - 0.01, lat + 0.01]]
ws = [{"id": "A", "url": "a", "text": "FIRING\nRANGE", "source": "NAVTEX", "category": "Military", "ends": None, "shapes": [{"ring": box(-72.5, 40.02)}]},
      {"id": "B", "url": "b", "text": "", "source": "Coastal", "category": "Aids to navigation", "ends": 60, "shapes": [{"point": [-72.5, 40.0]}]},
      {"id": "C", "url": "c", "text": "", "source": "Coastal", "category": "Hazards", "ends": None, "shapes": [{"point": [-72.5, 41.0]}]},
      {"id": "D", "url": "d", "text": "BAY RIDGE\nDREDGING\nMORE", "source": "Coastal", "category": "Operations", "ends": None, "shapes": [{"point": [-73.0, 40.0]}]}]
along = routes.warnings_along(route_, ws)
assert [(f["id"], f["leg"], f["severity"]) for f in along] == [("d", 0, "caution"), ("a", 1, "danger")], along
assert along[1]["text"] == "Military: A (NAVTEX)" and along[0]["text"] == "Operations: BAY RIDGE - DREDGING (Coastal)"
assert along[1]["eta"] > 3600 * 4  # (46 nm at 10 kn before the second leg starts)
assert len(routes.dedupe_findings(along + [{**along[0], "id": "e"}])) == 3  # (two warnings alike in words are both kept)

# wind on deck: a 20 kn head wind at 12 kn is 32 kn from dead ahead; a beam wind from port comes from 270° off the bow
# and swings forward with her way; calm with way on is her own speed from ahead
assert routes.deck_wind(20, 0, 0, 12) == {"speed": 32.0, "relative": 0, "bft": 7}
beam = routes.deck_wind(20, 270, 0, 12)
assert beam["speed"] == 23.3 and 270 < beam["relative"] < 315, beam
assert routes.deck_wind(0, 90, 45, 10) == {"speed": 10.0, "relative": 0, "bft": 3}
assert routes.deck_wind(None, 90, 0, 10) is None

# the arrival window, with a sea that slows her 1 kn after t = 10 h: 100 nm at 10 kn to arrive at 20 h leaves at about 9 h
# (the first 1 h at 10 kn, then 9 kn: 10 + 9 * 10 = 100); from a 0 h departure, 5 kn plus the 1 kn loss makes it
def sail(r):
    knots = float(r["speed"])
    t, nm = r["departure"], 100.0
    while nm > 0:
        v = knots - (1 if t >= 36000 else 0)
        step = min(nm, v * 0.01)
        nm -= step
        t += step / v * 3600
    return t
window = routes.arrive({"speed": 10, "departure": 0, "waypoints": [{"lng": 0, "lat": 0}, {"lng": 1, "lat": 0, "leg": {"speed": 7}}]},
                       20 * 3600, sail=sail)
assert abs(window["leave"] - 9 * 3600) < 120 and not window["late"], window
assert window["speed"] is not None and 5.4 < window["speed"] < 5.6, window  # (100 nm in 20 h: 5 kn, then 4 kn in the sea)
assert routes.arrive({"speed": 10, "departure": 0, "waypoints": []}, 3600, sail=sail)["speed"] is None  # (no speed makes 1 h)

print("ok")
