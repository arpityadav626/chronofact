"""
Tower / location map data from telecom CDR facts.

A cell tower is where the PHONE's signal was handled, not where the person stood (coverage can span kilometres).
Everything here is a lead for a human examiner. Speeds between towers are an upper-bound sanity check only.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .inconsistency import calculate_haversine_distance_km

IST = timezone(timedelta(hours=5, minutes=30))
IMPLAUSIBLE_KMH = 250.0   # faster than ground travel is normally sustained between two towers
MIN_LEG_KM = 1.0          # ignore sub-kilometre hops: they are tower hand-offs, not travel


_CDR_ROW = re.compile(r"^([^,]*),([^,]*),([^,]+),([^,]*),(-?\d{1,2}\.\d+),(-?\d{1,3}\.\d+)(?:,([^,]*))?$")


def _parse_t(t_min: str) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat((t_min or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def build_geo(facts: List[Dict[str, Any]]) -> Dict[str, Any]:
    points: List[Dict[str, Any]] = []
    skipped = 0
    for fct in facts:
        if fct.get("fact_type") != "TELECOM_CDR":
            continue
        # Stored raw_text is the verbatim CDR row: timestamp,msisdn,cell_tower_id,azimuth,latitude,longitude[,duration]
        m = _CDR_ROW.match((fct.get("raw_text") or "").strip())
        dt = _parse_t(fct.get("t_min", ""))
        if not m:
            skipped += 1
            continue
        lat, lon = float(m.group(5)), float(m.group(6))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            skipped += 1
            continue
        points.append({
            "fact_id": fct.get("id"), "evidence_id": fct.get("evidence_id"), "locator": fct.get("locator"),
            "msisdn": fct.get("actor") or m.group(2).strip() or "unknown",
            "tower": m.group(3).strip(), "lat": lat, "lon": lon,
            "duration_sec": (m.group(7) or "").strip() or None, "azimuth": m.group(4).strip() or None,
            "t_utc": dt.astimezone(timezone.utc).isoformat() if dt else fct.get("t_min"),
            "time_ist": dt.astimezone(IST).strftime("%d-%b-%Y %H:%M:%S IST") if dt else "",
            "_dt": dt,
        })
    points.sort(key=lambda p: (p["msisdn"], p["_dt"] or datetime.min.replace(tzinfo=timezone.utc)))
    legs: List[Dict[str, Any]] = []
    for a, b in zip(points, points[1:]):
        if a["msisdn"] != b["msisdn"] or not a["_dt"] or not b["_dt"]:
            continue
        km = calculate_haversine_distance_km(a["lat"], a["lon"], b["lat"], b["lon"])
        hours = (b["_dt"] - a["_dt"]).total_seconds() / 3600.0
        kmh = (km / hours) if hours > 0 else None
        flagged = km >= MIN_LEG_KM and (hours <= 0 or (kmh is not None and kmh > IMPLAUSIBLE_KMH))
        legs.append({"msisdn": a["msisdn"], "from_tower": a["tower"], "to_tower": b["tower"],
                     "from_time_ist": a["time_ist"], "to_time_ist": b["time_ist"],
                     "distance_km": round(km, 2), "minutes": round(hours * 60, 1),
                     "speed_kmh": round(kmh, 1) if kmh is not None else None, "implausible": flagged,
                     "fact_ids": [a.get("fact_id"), b.get("fact_id")]})
    for p in points:
        p.pop("_dt", None)
    return {"points": points, "legs": legs, "skipped_rows_without_coordinates": skipped,
            "note": "A tower shows where the phone's signal was handled, not exactly where the person was. "
                    "Speeds are straight-line distance divided by time and only flag impossible travel for review."}
