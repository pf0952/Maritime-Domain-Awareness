"""The sun along a passage, for checking the compass: where it rises and sets (its true bearing then, the amplitude), and
when it's low enough to take an azimuth of. Its place from NOAA's solar calculator (Meeus' low-precision formulas),
good to about 0.01° for years either side of now: far inside what a compass check can read.

At sunrise and sunset the bearing given is the sun's centre on the celestial horizon (true altitude 0°), the classic
amplitude: seen from the bridge, its lower limb is then about half its diameter above the visible horizon."""
import math

LOW = (5.0, 30.0)  # ° of altitude: an azimuth is best taken of a low sun, but clear of the haze and refraction on the horizon


def position(lat: float, lng: float, t: float) -> tuple:
    """The sun's true azimuth and altitude (°) at a place and a time (s since 1970, UTC)."""
    jc = (t / 86400 + 2440587.5 - 2451545) / 36525  # Julian centuries since J2000
    mean_long = (280.46646 + jc * (36000.76983 + 0.0003032 * jc)) % 360
    anomaly = math.radians(357.52911 + jc * (35999.05029 - 0.0001537 * jc))
    centre = (math.sin(anomaly) * (1.914602 - jc * (0.004817 + 0.000014 * jc)) + math.sin(2 * anomaly) * (0.019993 - 0.000101 * jc)
              + math.sin(3 * anomaly) * 0.000289)
    omega = math.radians(125.04 - 1934.136 * jc)
    apparent = math.radians(mean_long + centre - 0.00569 - 0.00478 * math.sin(omega))
    obliquity = math.radians(23 + (26 + (21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))) / 60) / 60 + 0.00256 * math.cos(omega))
    declination = math.asin(math.sin(obliquity) * math.sin(apparent))
    ra = math.atan2(math.cos(obliquity) * math.sin(apparent), math.cos(apparent))
    gmst = (280.46061837 + 360.98564736629 * (t / 86400 + 2440587.5 - 2451545)) % 360
    hour_angle = math.radians(gmst + lng) - ra
    phi = math.radians(lat)
    altitude = math.asin(math.sin(phi) * math.sin(declination) + math.cos(phi) * math.cos(declination) * math.cos(hour_angle))
    azimuth = math.atan2(-math.sin(hour_angle), math.tan(declination) * math.cos(phi) - math.sin(phi) * math.cos(hour_angle))
    return math.degrees(azimuth) % 360, math.degrees(altitude)


def amplitude(azimuth: float) -> str:
    """A rising or setting bearing as the amplitude is written: E 12.3° N is 077.7°."""
    east = azimuth < 180
    off = (90 - azimuth) if east else (azimuth - 270)
    return f"{'E' if east else 'W'} {abs(off):.1f}° {'N' if off > 0 else 'S'}"


def events(samples: list) -> list:
    """Sunrises, sunsets and low-sun windows along a passage, from its timeline ({t, lng, lat}, in order): each
    {kind: 'sunrise' | 'sunset' | 'low', t, lng, lat, bearing, amplitude?, until?}. Between samples the place and the
    sun's altitude are taken as changing evenly; an hour apart, that puts a sunrise within a minute or two."""
    out, low = [], None
    pts = [(s["t"], s["lng"], s["lat"], *position(s["lat"], s["lng"], s["t"])) for s in samples]
    if pts and LOW[0] < pts[0][4] < LOW[1]:  # (low already as she sets out)
        t, x, y, bearing, _ = pts[0]
        low = {"kind": "low", "t": t, "lng": round(x, 4), "lat": round(y, 4), "bearing": round(bearing, 1)}
    for (t0, x0, y0, _, a0), (t1, x1, y1, _, a1) in zip(pts, pts[1:]):
        for level in (0.0, *LOW):
            if (a0 - level) * (a1 - level) >= 0 or a0 == a1:
                continue
            f = (level - a0) / (a1 - a0)
            t, x, y = t0 + f * (t1 - t0), x0 + f * (x1 - x0), y0 + f * (y1 - y0)
            bearing = position(y, x, t)[0]
            rising = a1 > a0
            if level == 0.0:
                out.append({"kind": "sunrise" if rising else "sunset", "t": t, "lng": round(x, 4), "lat": round(y, 4),
                            "bearing": round(bearing, 1), "amplitude": amplitude(bearing)})
            elif (level == LOW[0]) == rising:  # into the window: up through 5°, or down through 30°
                low = {"kind": "low", "t": t, "lng": round(x, 4), "lat": round(y, 4), "bearing": round(bearing, 1)}
            elif low:
                out.append({**low, "until": t, "until_bearing": round(bearing, 1)})
                low = None
    if low:  # (still low as she arrives)
        out.append({**low, "until": pts[-1][0], "until_bearing": round(pts[-1][3], 1)})
    return sorted(out, key=lambda e: e["t"])


if __name__ == "__main__":
    import calendar

    # Greenwich at the March equinox 2026 (20 Mar 14:46 UTC): noon altitude about 90 − 51.48 = 38.5°, due south
    az, alt = position(51.4769, 0.0, calendar.timegm((2026, 3, 20, 12, 7, 0)))
    assert abs(alt - 38.5) < 0.3 and abs(az - 180) < 1, (az, alt)
    # New York, 21 Jun 2026: sunrise about 09:25 UTC, bearing about 058°
    day = calendar.timegm((2026, 6, 21, 0, 0, 0))
    samples = [{"t": day + h * 3600, "lng": -74.0, "lat": 40.7} for h in range(24)]
    rise = next(e for e in events(samples) if e["kind"] == "sunrise")
    assert abs(rise["t"] - (day + 9 * 3600 + 25 * 60)) < 10 * 60 and abs(rise["bearing"] - 58) < 1.5, rise
    assert rise["amplitude"].startswith("E 3") and rise["amplitude"].endswith("N")
    low = [e for e in events(samples) if e["kind"] == "low"]
    assert len(low) == 2 and all(e["until"] > e["t"] for e in low), low  # (morning, and afternoon to the day's end)
    assert low[1]["until"] == samples[-1]["t"]
    assert amplitude(102.0) == "E 12.0° S" and amplitude(290.0) == "W 20.0° N"
    print("ok")
