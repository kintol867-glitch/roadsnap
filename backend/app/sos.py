"""SOS signal: a rider shares a live location until they press Done.

Nearby RoadSnap users (within NEARBY_RADIUS_M) see the signal on their map, and the admin sees it on
the SOS page. RoadSnap is not an emergency service: the rider's own location is simply shown to
people close by who may be able to help.

Alerts live in their own table, created automatically the first time it is needed.
"""
import math
import re
from datetime import datetime, timedelta

from flask import request, jsonify

from app import db
from app.duplicates import distance_m

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9-]{16,64}$")
PHONE_RE = re.compile(r"^[0-9+()\- ]{7,20}$")
TYPES = ("accident", "breakdown", "danger", "other")
OPEN_STATUSES = ("open", "acknowledged")
ADMIN_STATUSES = ("open", "acknowledged", "resolved", "false_alarm")
MAX_PER_HOUR = 5          # per device, so one phone can't flood the dashboard
REUSE_WITHIN = timedelta(minutes=30)   # an open alert with an update this recent is reused, not duplicated
NEARBY_RADIUS_M = 1000                  # who is told about a signal
NEARBY_MAX_M = 3000
LIVE_WITHIN = timedelta(minutes=5)      # no update for this long = phone closed or lost signal, hide from nearby users


class SosAlert(db.Model):
    __tablename__ = "SosAlerts"
    AlertID = db.Column(db.Integer, primary_key=True)
    DeviceId = db.Column(db.String(64), nullable=False, index=True)
    Latitude = db.Column(db.Float, nullable=False)
    Longitude = db.Column(db.Float, nullable=False)
    Accuracy = db.Column(db.Float)
    AlertType = db.Column(db.String(12), default="other")
    Note = db.Column(db.String(200))
    Phone = db.Column(db.String(20))
    Status = db.Column(db.String(14), default="open", index=True)
    AdminNote = db.Column(db.String(200))
    CreatedAt = db.Column(db.DateTime, default=datetime.utcnow)
    UpdatedAt = db.Column(db.DateTime, default=datetime.utcnow)


_table_ready = False


def ensure_table():
    global _table_ready
    if _table_ready:
        return True
    try:
        SosAlert.__table__.create(bind=db.engine, checkfirst=True)
        _table_ready = True
    except Exception:
        return False
    return True


def _device():
    value = (request.headers.get("X-Device-Id") or "").strip()
    return value if DEVICE_ID_RE.match(value) else None


def _num(value, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def _public(a):
    return {"alert_id": a.AlertID, "status": a.Status, "created_at": a.CreatedAt.isoformat(), "admin_note": a.AdminNote or ""}


# ---------------------------------------------------------------- rider side (public)
def sos_create_view():
    """POST /api/reports/sos  {lat, lng, accuracy, type, note, phone}  header X-Device-Id"""
    device = _device()
    if not device:
        return jsonify({"error": "This device can't be identified. Reload the page and try again."}), 400
    if not ensure_table():
        return jsonify({"error": "The alert service is not available right now. Please call 911."}), 503

    data = request.get_json(silent=True) or {}
    lat, lng = _num(data.get("lat"), -90, 90), _num(data.get("lng"), -180, 180)
    if lat is None or lng is None:
        return jsonify({"error": "Your location is needed to send an alert."}), 400
    alert_type = data.get("type") if data.get("type") in TYPES else "other"
    note = (data.get("note") or "").strip()[:200]
    phone = (data.get("phone") or "").strip()
    if phone and not PHONE_RE.match(phone):
        return jsonify({"error": "Phone number looks wrong. Use digits only, for example 09171234567."}), 400
    accuracy = _num(data.get("accuracy"), 0, 100000)

    now = datetime.utcnow()
    # A live update names its alert: if the admin or rider already closed it, say so instead of starting a new one.
    try:
        claimed = db.session.get(SosAlert, int(data.get("alert_id"))) if data.get("alert_id") else None
    except (TypeError, ValueError):
        claimed = None
    if claimed and claimed.DeviceId == device and claimed.Status not in OPEN_STATUSES:
        return jsonify({**_public(claimed), "closed": True, "message": "This alert is closed."})
    existing = (SosAlert.query.filter(SosAlert.DeviceId == device, SosAlert.Status.in_(OPEN_STATUSES),
                                      SosAlert.UpdatedAt >= now - REUSE_WITHIN)
                .order_by(SosAlert.AlertID.desc()).first())
    if existing:  # same person tapping again: update the alert instead of making another one
        existing.Latitude, existing.Longitude, existing.Accuracy = lat, lng, accuracy
        existing.AlertType, existing.Note, existing.Phone, existing.UpdatedAt = alert_type, note or existing.Note, phone or existing.Phone, now
        db.session.commit()
        return jsonify({**_public(existing), "message": "Your alert was updated.", "updated": True})

    recent = SosAlert.query.filter(SosAlert.DeviceId == device, SosAlert.CreatedAt >= now - timedelta(hours=1)).count()
    if recent >= MAX_PER_HOUR:
        return jsonify({"error": "Too many alerts from this phone. Please call 911."}), 429

    alert = SosAlert(DeviceId=device, Latitude=lat, Longitude=lng, Accuracy=accuracy, AlertType=alert_type,
                     Note=note, Phone=phone or None, Status="open", CreatedAt=now, UpdatedAt=now)
    db.session.add(alert)
    db.session.commit()
    return jsonify({**_public(alert), "message": "Alert sent to the admin.", "updated": False}), 201


def sos_status_view(alert_id):
    """GET /api/reports/sos/<id>  -> the rider's own alert (device must match)"""
    device = _device()
    if not ensure_table():
        return jsonify({"error": "Not available"}), 503
    alert = db.session.get(SosAlert, alert_id)
    if not alert or not device or alert.DeviceId != device:
        return jsonify({"error": "Alert not found"}), 404
    return jsonify(_public(alert))


def sos_cancel_view(alert_id):
    """POST /api/reports/sos/<id>/cancel  -> "false alarm" by the rider"""
    device = _device()
    if not ensure_table():
        return jsonify({"error": "Not available"}), 503
    alert = db.session.get(SosAlert, alert_id)
    if not alert or not device or alert.DeviceId != device:
        return jsonify({"error": "Alert not found"}), 404
    if alert.Status in OPEN_STATUSES:
        alert.Status, alert.UpdatedAt = "false_alarm", datetime.utcnow()
        alert.AdminNote = ((alert.AdminNote + " | ") if alert.AdminNote else "") + "Cancelled by the rider"
        db.session.commit()
    return jsonify(_public(alert))


def sos_done_view(alert_id):
    """POST /api/reports/sos/<id>/done  -> the rider is safe / finished: stop sharing"""
    device = _device()
    if not ensure_table():
        return jsonify({"error": "Not available"}), 503
    alert = db.session.get(SosAlert, alert_id)
    if not alert or not device or alert.DeviceId != device:
        return jsonify({"error": "Alert not found"}), 404
    if alert.Status in OPEN_STATUSES:
        alert.Status, alert.UpdatedAt = "resolved", datetime.utcnow()
        alert.AdminNote = ((alert.AdminNote + " | ") if alert.AdminNote else "") + "Ended by the rider (Done)"
        db.session.commit()
    return jsonify(_public(alert))


def sos_nearby_view():
    """GET /api/reports/sos/nearby?lat=&lng=&radius=  -> live signals close to this user.

    Your own signal is left out. Signals that stopped updating are hidden.
    """
    if not ensure_table():
        return jsonify({"alerts": []})
    lat, lng = _num(request.args.get("lat"), -90, 90), _num(request.args.get("lng"), -180, 180)
    if lat is None or lng is None:
        return jsonify({"error": "lat and lng are required"}), 400
    radius = _num(request.args.get("radius"), 50, NEARBY_MAX_M) or NEARBY_RADIUS_M
    me = _device()
    now = datetime.utcnow()

    dlat = radius * 1.5 / 111320.0
    dlng = dlat / max(math.cos(math.radians(lat)), 0.1)
    rows = SosAlert.query.filter(
        SosAlert.Status.in_(OPEN_STATUSES),
        SosAlert.UpdatedAt >= now - LIVE_WITHIN,
        SosAlert.Latitude.between(lat - dlat, lat + dlat),
        SosAlert.Longitude.between(lng - dlng, lng + dlng),
    ).all()
    out = []
    for a in rows:
        if me and a.DeviceId == me:
            continue
        d = distance_m(lat, lng, a.Latitude, a.Longitude)
        if d <= radius:
            out.append({
                "alert_id": a.AlertID, "type": a.AlertType, "note": a.Note or "",
                "latitude": a.Latitude, "longitude": a.Longitude, "accuracy": a.Accuracy,
                "distance_m": int(round(d)),
                "minutes_ago": int((now - a.CreatedAt).total_seconds() // 60),
                "updated_seconds_ago": int((now - a.UpdatedAt).total_seconds()),
            })
    out.sort(key=lambda x: x["distance_m"])
    return jsonify({"alerts": out[:20], "radius_m": int(radius)})


# ---------------------------------------------------------------- admin side (wrapped in admin_required)
def sos_list_view():
    """GET /api/admin/sos?status=active|all"""
    if not ensure_table():
        return jsonify({"alerts": [], "open": 0, "acknowledged": 0, "total": 0})
    show_all = request.args.get("status") == "all"
    query = SosAlert.query
    if not show_all:
        query = query.filter(SosAlert.Status.in_(OPEN_STATUSES))
    rows = query.order_by(SosAlert.Status.asc(), SosAlert.AlertID.desc()).limit(100).all()
    now = datetime.utcnow()
    per_device = dict(db.session.query(SosAlert.DeviceId, db.func.count()).group_by(SosAlert.DeviceId).all())
    alerts = [{
        "alert_id": a.AlertID, "type": a.AlertType, "note": a.Note or "", "phone": a.Phone or "",
        "latitude": a.Latitude, "longitude": a.Longitude, "accuracy": a.Accuracy,
        "status": a.Status, "admin_note": a.AdminNote or "",
        "created_at": a.CreatedAt.isoformat(), "updated_at": a.UpdatedAt.isoformat(),
        "minutes_ago": int((now - a.CreatedAt).total_seconds() // 60),
        "updated_seconds_ago": int((now - a.UpdatedAt).total_seconds()),
        "device": a.DeviceId[-6:], "alerts_from_device": per_device.get(a.DeviceId, 1),
    } for a in rows]
    # open alerts first, newest first inside each group
    order = {"open": 0, "acknowledged": 1}
    alerts.sort(key=lambda x: (order.get(x["status"], 2), -x["alert_id"]))
    return jsonify({
        "alerts": alerts,
        "open": sum(1 for a in alerts if a["status"] == "open"),
        "acknowledged": sum(1 for a in alerts if a["status"] == "acknowledged"),
        "total": len(alerts),
    })


def sos_update_view(alert_id):
    """PATCH /api/admin/sos/<id>  {status, note}"""
    if not ensure_table():
        return jsonify({"error": "Not available"}), 503
    alert = db.session.get(SosAlert, alert_id)
    if not alert:
        return jsonify({"error": "Alert not found"}), 404
    data = request.get_json(silent=True) or {}
    status = data.get("status")
    if status is not None:
        if status not in ADMIN_STATUSES:
            return jsonify({"error": "Status must be open, acknowledged, resolved or false_alarm."}), 400
        alert.Status = status
    if "note" in data:
        alert.AdminNote = (data.get("note") or "").strip()[:200]
    alert.UpdatedAt = datetime.utcnow()
    db.session.commit()
    return jsonify({"message": "Alert updated", "status": alert.Status})