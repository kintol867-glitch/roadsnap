"""'Still there?' votes on map reports.

Riders can tap "Still there" or "Looks fixed" on a pin. One vote per device per
spot (tap the same button again to take the vote back). Votes never change a
report's status by themselves: they are a signal for the admin, who decides.

The votes live in their own table, created automatically the first time it is
needed, so models.py does not need to change.
"""
import os
import re
from datetime import datetime

from flask import request, jsonify

from app import db
from app.models.models import Report
from app.duplicates import nearby_reports

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9-]{16,64}$")
VOTES = ("still_there", "looks_fixed")
INACTIVE_STATUSES = ("fixed", "removed")
# This many riders saying "looks fixed" flags the spot for the admin to check.
NEEDS_CHECK_VOTES = int(os.environ.get("ROADSNAP_FIXED_VOTES", "3"))


class ReportConfirmation(db.Model):
    __tablename__ = "ReportConfirmations"
    ConfirmationID = db.Column(db.Integer, primary_key=True)
    ReportID = db.Column(db.Integer, nullable=False, index=True)
    DeviceId = db.Column(db.String(64), nullable=False)
    Vote = db.Column(db.String(12), nullable=False)
    CreatedAt = db.Column(db.DateTime, default=datetime.utcnow)
    __table_args__ = (
        db.UniqueConstraint("ReportID", "DeviceId", name="uq_confirm_report_device"),
    )


_table_ready = False


def ensure_table():
    """Create the votes table if it is missing. False if the database refuses."""
    global _table_ready
    if _table_ready:
        return True
    try:
        ReportConfirmation.__table__.create(bind=db.engine, checkfirst=True)
        _table_ready = True
    except Exception:
        return False
    return True


def clean_device_id(value):
    value = (value or "").strip()
    return value if DEVICE_ID_RE.match(value) else None


def counts_for(report_ids):
    """{report_id: {"still_there": n, "looks_fixed": n}} for the given reports."""
    ids = list(report_ids)
    if not ids or not ensure_table():
        return {}
    rows = (
        db.session.query(ReportConfirmation.ReportID, ReportConfirmation.Vote, db.func.count())
        .filter(ReportConfirmation.ReportID.in_(ids))
        .group_by(ReportConfirmation.ReportID, ReportConfirmation.Vote)
        .all()
    )
    out = {}
    for report_id, vote, n in rows:
        out.setdefault(report_id, {"still_there": 0, "looks_fixed": 0})[vote] = n
    return out


def _total(counts, ids):
    still = sum(counts.get(i, {}).get("still_there", 0) for i in ids)
    fixed = sum(counts.get(i, {}).get("looks_fixed", 0) for i in ids)
    return still, fixed


def attach_confirmations(reports, items, device_id=None):
    """Add item["confirm"] to each JSON item (call after annotate_clusters).

    A spot's votes are the votes on all the reports folded into its pin. A rider
    can't vote on a spot they reported themselves: their report already counts.
    """
    if not items or not ensure_table():
        return items
    members = {}
    owners = {}
    for report, item in zip(reports, items):
        key = item.get("cluster_id") or item["report_id"]
        members.setdefault(key, []).append(item["report_id"])
        if report.DeviceId:
            owners.setdefault(key, set()).add(report.DeviceId)

    counts = counts_for([i["report_id"] for i in items])
    mine = {}
    if device_id:
        rows = ReportConfirmation.query.filter_by(DeviceId=device_id).all()
        mine = {r.ReportID: r.Vote for r in rows}

    for item in items:
        key = item.get("cluster_id") or item["report_id"]
        ids = members.get(key, [item["report_id"]])
        still, fixed = _total(counts, ids)
        my_vote = next((mine[i] for i in ids if i in mine), None)
        reason = None
        if not device_id:
            reason = "Voting needs this device to be recognised. Reload the page."
        elif device_id in owners.get(key, set()):
            reason = "You reported this spot, so your report already counts."
        item["confirm"] = {
            "still_there": still,
            "looks_fixed": fixed,
            "my_vote": my_vote,
            "can_vote": reason is None,
            "reason": reason,
            "needs_check": fixed >= NEEDS_CHECK_VOTES,
        }
    return items


def confirm_report(report_id):
    """POST /api/reports/<id>/confirm   body: {"vote": "still_there" | "looks_fixed"}
    Header X-Device-Id says who is voting. Sending the same vote again removes it."""
    device_id = clean_device_id(request.headers.get("X-Device-Id"))
    if not device_id:
        return jsonify({"error": "This device could not be recognised. Reload the page and try again."}), 400

    data = request.get_json(silent=True) or {}
    vote = data.get("vote")
    if vote not in VOTES:
        return jsonify({"error": "vote must be 'still_there' or 'looks_fixed'"}), 400

    report = Report.query.get(report_id)
    if not report or report.Status == "removed":
        return jsonify({"error": "Report not found"}), 404
    if report.Status in INACTIVE_STATUSES:
        return jsonify({"error": "This spot is already marked as fixed."}), 400

    # The spot = this report plus the active reports folded into the same pin.
    spot_ids = [report.ReportID]
    spot_devices = {report.DeviceId} if report.DeviceId else set()
    if report.locations:
        loc = report.locations[0]
        for other in nearby_reports(float(loc.Latitude), float(loc.Longitude), exclude_id=report.ReportID):
            spot_ids.append(other["report_id"])
            if other["device_id"]:
                spot_devices.add(other["device_id"])
    if device_id in spot_devices:
        return jsonify({"error": "You reported this spot, so your report already counts."}), 400

    if not ensure_table():
        return jsonify({"error": "Voting isn't available right now."}), 503

    existing = ReportConfirmation.query.filter_by(ReportID=report_id, DeviceId=device_id).first()
    if existing and existing.Vote == vote:
        db.session.delete(existing)      # same button again: take the vote back
        my_vote = None
    elif existing:
        existing.Vote = vote
        my_vote = vote
    else:
        db.session.add(ReportConfirmation(ReportID=report_id, DeviceId=device_id, Vote=vote))
        my_vote = vote
    db.session.commit()

    still, fixed = _total(counts_for(spot_ids), spot_ids)
    return jsonify(
        {
            "report_id": report_id,
            "still_there": still,
            "looks_fixed": fixed,
            "my_vote": my_vote,
            "needs_check": fixed >= NEEDS_CHECK_VOTES,
        }
    )