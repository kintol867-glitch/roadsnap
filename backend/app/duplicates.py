"""Duplicate-report handling (no database change needed).

Two reports count as "the same spot" when both are still active (not fixed or
removed), both show damage, and their pins are within RADIUS_M metres. GPS is
only accurate to about 10 m, so the default is 20 m.
"""
import math
import os

from app import db
from app.models.models import Report, Location, DetectionResult

RADIUS_M = float(os.environ.get("ROADSNAP_DUP_RADIUS_M", "20"))
INACTIVE_STATUSES = ("fixed", "removed")
SEVERITY_RANK = {"Minor": 1, "Moderate": 2, "Severe": 3}


def distance_m(lat1, lng1, lat2, lng2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearby_reports(lat, lng, exclude_id=None, radius_m=None):
    """Active reports with damage within radius_m of the point, nearest first."""
    radius_m = radius_m or RADIUS_M
    dlat = radius_m * 1.5 / 111320.0
    dlng = dlat / max(math.cos(math.radians(lat)), 0.1)

    no_damage = db.session.query(DetectionResult.ReportID).filter(
        DetectionResult.DamageType == "none"
    )
    query = (
        db.session.query(Report, Location)
        .join(Location, Location.ReportID == Report.ReportID)
        .filter(
            Report.Status.notin_(INACTIVE_STATUSES),
            db.not_(db.and_(Report.LocationCheck == "mismatch", Report.Status != "verified")),
            Report.ReportID.notin_(no_damage),
            Location.Latitude.between(lat - dlat, lat + dlat),
            Location.Longitude.between(lng - dlng, lng + dlng),
        )
    )
    if exclude_id is not None:
        query = query.filter(Report.ReportID != exclude_id)

    found = []
    for report, loc in query.all():
        d = distance_m(lat, lng, float(loc.Latitude), float(loc.Longitude))
        if d <= radius_m:
            found.append(
                {
                    "report_id": report.ReportID,
                    "device_id": report.DeviceId,
                    "submitted_at": report.SubmittedAt,
                    "distance_m": round(d),
                }
            )
    found.sort(key=lambda o: o["distance_m"])
    return found


def people_count(others, own_device_id=None):
    """How many different people (devices) reported this spot, counting the caller."""
    devices = {o["device_id"] for o in others if o["device_id"]}
    anonymous = sum(1 for o in others if not o["device_id"])
    if own_device_id:
        devices.add(own_device_id)
    return len(devices) + anonymous + (0 if own_device_id else 1)


def describe_duplicate(report, others):
    """The 'duplicate' block returned right after a report is submitted."""
    if not others:
        return {"found": False}
    first = min(others, key=lambda o: (o["submitted_at"], o["report_id"]))
    same_device_before = any(
        o["device_id"] and o["device_id"] == report.DeviceId for o in others
    )
    return {
        "found": True,
        "of": first["report_id"],
        "first_reported": first["submitted_at"].isoformat() if first["submitted_at"] else None,
        "total_reports": len(others) + 1,
        "people": people_count(others, report.DeviceId),
        "same_device": same_device_before,
    }


def annotate_clusters(reports, items):
    """Add cluster_id / cluster_size / cluster_people / cluster_severity to each item.

    `reports` are the ORM rows and `items` the matching JSON dicts (same order).
    The report with the lowest id is the cluster's main pin.
    """
    n = len(items)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def active(i):
        it = items[i]
        det = it.get("detection")
        return (
            it.get("location")
            and det
            and det.get("damage_type") != "none"
            and it.get("status") not in INACTIVE_STATUSES
            and not (it.get("location_check") == "mismatch" and it.get("status") != "verified")
        )

    cell = 0.0003  # about 33 m, larger than the radius
    grid = {}
    for i in range(n):
        if not active(i):
            continue
        lat = float(items[i]["location"]["latitude"])
        lng = float(items[i]["location"]["longitude"])
        key = (int(lat // cell), int(lng // cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in grid.get((key[0] + dx, key[1] + dy), ()):
                    lat2 = float(items[j]["location"]["latitude"])
                    lng2 = float(items[j]["location"]["longitude"])
                    if distance_m(lat, lng, lat2, lng2) <= RADIUS_M:
                        a, b = find(i), find(j)
                        if a != b:
                            parent[max(a, b)] = min(a, b)
        grid.setdefault(key, []).append(i)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i) if active(i) else i, []).append(i)

    for members in groups.values():
        ids = [items[i]["report_id"] for i in members]
        devices = {reports[i].DeviceId for i in members if reports[i].DeviceId}
        anonymous = sum(1 for i in members if not reports[i].DeviceId)
        severities = [
            (items[i].get("detection") or {}).get("severity") for i in members
        ]
        worst = max(severities, key=lambda s: SEVERITY_RANK.get(s, 0), default=None)
        for i in members:
            items[i]["cluster_id"] = min(ids)
            items[i]["cluster_size"] = len(members)
            items[i]["cluster_people"] = len(devices) + anonymous
            items[i]["cluster_severity"] = worst
    return items