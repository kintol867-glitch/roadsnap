"""Repair-priority ranking for the admin (no database change needed).

Reports of the same spot are grouped (same 20 m rule as the map). Each open spot
gets a score so the barangay / LGU knows what to repair first:

    severity   Severe 30, Moderate 20, Minor 10
    people     +5 for every different person who reported it (up to 5 people)
    confirms   +2 for every "still there" vote (up to 5 votes)
    waiting    +1 for every 3 days it has been open (up to 10 points)

The reasons are returned with each spot so the admin can see why it ranks high.
"""
import csv
import io
from datetime import datetime

from flask import jsonify, request, Response

from app import db
from app.models.models import Report, Location, DetectionResult
from app.duplicates import annotate_clusters, INACTIVE_STATUSES

SEVERITY_POINTS = {"Severe": 30, "Moderate": 20, "Minor": 10}


def _days_between(start, end):
    if not start or not end:
        return None
    return max((end - start).total_seconds() / 86400.0, 0.0)


def _items_for(reports):
    items = []
    for r in reports:
        loc = r.locations[0] if r.locations else None
        det = DetectionResult.query.filter_by(ReportID=r.ReportID).first()
        items.append(
            {
                "report_id": r.ReportID,
                "status": r.Status,
                "location_check": r.LocationCheck,
                "location": {"latitude": float(loc.Latitude), "longitude": float(loc.Longitude)} if loc else None,
                "detection": {"damage_type": det.DamageType, "severity": det.Severity} if det else None,
            }
        )
    return items


def _score(severity, people, still_there, age_days):
    parts = [
        (SEVERITY_POINTS.get(severity, 5), f"{severity or 'Unrated'} damage"),
        (5 * min(people, 5), f"{people} {'person' if people == 1 else 'people'} reported it"),
        (2 * min(still_there, 5), f"{still_there} 'still there' vote{'s' if still_there != 1 else ''}"),
        (min(int(age_days // 3), 10), f"open {int(age_days)} day{'s' if int(age_days) != 1 else ''}"),
    ]
    return sum(p for p, _ in parts), [text for p, text in parts if p > 0]


def build_priority(now=None):
    """Return {"summary": {...}, "spots": [...], "by_type": {...}}."""
    from app.confirmations import counts_for, NEEDS_CHECK_VOTES

    now = now or datetime.utcnow()
    reports = Report.query.order_by(Report.ReportID).all()
    items = _items_for(reports)
    annotate_clusters(reports, items)
    counts = counts_for([r.ReportID for r in reports])

    by_id = {r.ReportID: r for r in reports}
    groups = {}
    for it in items:
        det = it.get("detection")
        if (
            not it.get("location")
            or not det
            or det.get("damage_type") == "none"
            or it["status"] in INACTIVE_STATUSES
            or (it.get("location_check") == "mismatch" and it["status"] != "verified")
        ):
            continue
        groups.setdefault(it.get("cluster_id", it["report_id"]), []).append(it)

    spots = []
    for cid, members in groups.items():
        ids = [m["report_id"] for m in members]
        main = next(m for m in members if m["report_id"] == cid) if any(m["report_id"] == cid for m in members) else members[0]
        first = min((by_id[i].SubmittedAt for i in ids if by_id[i].SubmittedAt), default=now)
        age = _days_between(first, now) or 0.0
        still = sum(counts.get(i, {}).get("still_there", 0) for i in ids)
        fixed_votes = sum(counts.get(i, {}).get("looks_fixed", 0) for i in ids)
        severity = main.get("cluster_severity") or (main["detection"] or {}).get("severity")
        people = main.get("cluster_people") or 1
        score, reasons = _score(severity, people, still, age)
        spots.append(
            {
                "rank": 0,
                "report_id": cid,
                "report_ids": ids,
                "damage_type": main["detection"]["damage_type"],
                "severity": severity,
                "people": people,
                "reports": len(ids),
                "still_there": still,
                "looks_fixed": fixed_votes,
                "needs_check": fixed_votes >= NEEDS_CHECK_VOTES,
                "days_open": round(age, 1),
                "first_reported": first.isoformat() if hasattr(first, "isoformat") else None,
                "status": main["status"],
                "latitude": main["location"]["latitude"],
                "longitude": main["location"]["longitude"],
                "score": score,
                "reasons": reasons,
            }
        )
    spots.sort(key=lambda s: (-s["score"], -s["days_open"], s["report_id"]))
    for i, s in enumerate(spots, 1):
        s["rank"] = i

    # repair statistics
    fixed_days = []
    fixed_this_month = 0
    for r in reports:
        if r.Status == "fixed":
            fa = getattr(r, "FixedAt", None)
            d = _days_between(r.SubmittedAt, fa)
            if d is not None:
                fixed_days.append(d)
            if fa and fa.year == now.year and fa.month == now.month:
                fixed_this_month += 1
    by_type = {}
    for s in spots:
        by_type[s["damage_type"]] = by_type.get(s["damage_type"], 0) + 1

    summary = {
        "open_spots": len(spots),
        "severe_spots": sum(1 for s in spots if s["severity"] == "Severe"),
        "waiting_over_14_days": sum(1 for s in spots if s["days_open"] > 14),
        "needs_check": sum(1 for s in spots if s["needs_check"]),
        "fixed_total": sum(1 for r in reports if r.Status == "fixed"),
        "fixed_this_month": fixed_this_month,
        "avg_days_to_fix": round(sum(fixed_days) / len(fixed_days), 1) if fixed_days else None,
    }
    return {"summary": summary, "spots": spots, "by_type": by_type}


def priority_view():
    """GET /api/admin/priority?limit=50"""
    data = build_priority()
    try:
        limit = max(1, min(int(request.args.get("limit", 50)), 500))
    except ValueError:
        limit = 50
    data["total_spots"] = len(data["spots"])
    data["spots"] = data["spots"][:limit]
    return jsonify(data)


def priority_export_view():
    """GET /api/admin/priority/export -> CSV of every open spot, highest priority first."""
    data = build_priority()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Rank", "Report ID", "Damage", "Severity", "Score", "People", "Reports", "Still there votes",
                "Looks fixed votes", "Days open", "First reported", "Status", "Latitude", "Longitude",
                "Google Maps", "Why"])
    for s in data["spots"]:
        w.writerow([s["rank"], s["report_id"], s["damage_type"], s["severity"], s["score"], s["people"],
                    s["reports"], s["still_there"], s["looks_fixed"], s["days_open"], s["first_reported"],
                    s["status"], s["latitude"], s["longitude"],
                    f"https://www.google.com/maps?q={s['latitude']},{s['longitude']}", "; ".join(s["reasons"])])
    stamp = datetime.utcnow().strftime("%Y%m%d")
    return Response(
        "﻿" + out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=roadsnap_repair_priority_{stamp}.csv"},
    )