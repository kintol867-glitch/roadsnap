"""Sponsored local-business pins (vulcanizing, car wash, vendo wash, ...), paid by GCash / Maya.

Flow
  1. A shop owner opens advertise.html, places a pin, picks a plan and pays.
  2. Payment goes through PayMongo hosted checkout (GCash / Maya / card). If PayMongo is not set up,
     the page shows your GCash number instead and the admin confirms the payment by hand.
  3. After payment the ad waits for the admin to approve it (set ROADSNAP_AD_AUTO_APPROVE=1 to skip).
  4. Active ads show on the Map and Navigate pages, and as "nearby help" when a rider shares a breakdown SOS.
  5. The owner keeps a private link (the token) to see views, calls, directions and to renew.

Payments are never trusted from the browser or from the webhook body alone: after PayMongo tells us a
session was paid, we ask PayMongo for that session ourselves and check the amount.

Settings (.env), all optional:
  ROADSNAP_PAYMONGO_SECRET_KEY      sk_test_... for the demo, sk_live_... when you really collect money
  ROADSNAP_PAYMONGO_WEBHOOK_SECRET  whsk_... from the webhook you create in the PayMongo dashboard
  ROADSNAP_PAY_METHODS              default "gcash,paymaya"
  ROADSNAP_PUBLIC_URL               e.g. https://roadsnap.example.com (used for the return link after paying)
  ROADSNAP_AD_PRICE_BASIC           pesos per period, default 199
  ROADSNAP_AD_PRICE_FEATURED        pesos per period, default 499
  ROADSNAP_AD_DAYS                  length of one period, default 30
  ROADSNAP_AD_AUTO_APPROVE          1 = show the ad right after payment, default 0 (admin approves first)
  ROADSNAP_GCASH_NUMBER, ROADSNAP_GCASH_NAME   shown for manual payments
"""
import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import time
from datetime import datetime, timedelta

from flask import Response, jsonify, request

from app import db
from app.duplicates import distance_m

CATEGORIES = {
    "vulcanizing": {"label": "Vulcanizing / tire shop", "icon": "🛞"},
    "carwash": {"label": "Car wash", "icon": "🚗"},
    "vendo": {"label": "Vendo wash (self-service)", "icon": "💧"},
    "repair": {"label": "Motorcycle / auto repair", "icon": "🔧"},
    "gas": {"label": "Gas station", "icon": "⛽"},
    "other": {"label": "Other roadside service", "icon": "📍"},
}
BREAKDOWN_CATEGORIES = ("vulcanizing", "repair")

PH_BOUNDS = {"lat": (4.0, 22.0), "lng": (116.0, 127.5)}
PHONE_RE = re.compile(r"^[0-9+()\- ]{7,20}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s]{2,20}$")
TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")
REF_RE = re.compile(r"^[A-Za-z0-9\- ]{4,40}$")
LINK_RE = re.compile(r"(https?:|www\.|\.com\b|\.ph\b|bit\.ly)", re.I)

MAX_NEW_PER_HOUR = 5
NEARBY_DEFAULT_M = 5000
NEARBY_MAX_M = 20000


def _int_env(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def plans():
    return {
        "basic": {
            "label": "Basic", "price": _int_env("ROADSNAP_AD_PRICE_BASIC", 199),
            "features": ["Your pin on the Map and Navigate pages", "Call and directions buttons", "Views, calls and directions report"],
        },
        "featured": {
            "label": "Featured", "price": _int_env("ROADSNAP_AD_PRICE_FEATURED", 499),
            "features": ["Everything in Basic", "Bigger gold pin, shown first", "Shown to riders who share a breakdown SOS nearby"],
        },
    }


def period_days():
    return _int_env("ROADSNAP_AD_DAYS", 30)


def auto_approve():
    return os.environ.get("ROADSNAP_AD_AUTO_APPROVE", "0") == "1"


def paymongo_key():
    return os.environ.get("ROADSNAP_PAYMONGO_SECRET_KEY", "").strip()


def payment_mode():
    return "paymongo" if paymongo_key() else "manual"


# ---------------------------------------------------------------- tables
class Ad(db.Model):
    __tablename__ = "Ads"
    AdID = db.Column(db.Integer, primary_key=True)
    Token = db.Column(db.String(32), unique=True, nullable=False)
    BusinessName = db.Column(db.String(60), nullable=False)
    Category = db.Column(db.String(20), nullable=False)
    Latitude = db.Column(db.Float, nullable=False)
    Longitude = db.Column(db.Float, nullable=False)
    Address = db.Column(db.String(120))
    Phone = db.Column(db.String(20))
    Hours = db.Column(db.String(40))
    Description = db.Column(db.String(120))
    Email = db.Column(db.String(120))
    Plan = db.Column(db.String(10), default="basic")
    Status = db.Column(db.String(16), default="pending_payment", index=True)
    # pending_payment | pending_review | active | paused | rejected
    Approved = db.Column(db.Boolean, default=False)
    RejectReason = db.Column(db.String(200))
    CreatedAt = db.Column(db.DateTime, default=datetime.utcnow)
    PaidAt = db.Column(db.DateTime)
    ExpiresAt = db.Column(db.DateTime)
    Views = db.Column(db.Integer, default=0)
    Calls = db.Column(db.Integer, default=0)
    Directions = db.Column(db.Integer, default=0)
    CreatorKey = db.Column(db.String(64), index=True)


class AdPayment(db.Model):
    __tablename__ = "AdPayments"
    PaymentID = db.Column(db.Integer, primary_key=True)
    AdID = db.Column(db.Integer, nullable=False, index=True)
    Provider = db.Column(db.String(10), nullable=False)          # paymongo | manual
    ProviderRef = db.Column(db.String(64), unique=True)           # checkout session id, or the rider-typed reference
    AmountCentavos = db.Column(db.Integer, nullable=False)
    Plan = db.Column(db.String(10))
    Status = db.Column(db.String(10), default="created")          # created | submitted | paid | failed
    Method = db.Column(db.String(12))
    CreatedAt = db.Column(db.DateTime, default=datetime.utcnow)
    PaidAt = db.Column(db.DateTime)


_tables_ready = False


def ensure_tables():
    global _tables_ready
    if _tables_ready:
        return True
    try:
        Ad.__table__.create(bind=db.engine, checkfirst=True)
        AdPayment.__table__.create(bind=db.engine, checkfirst=True)
        _tables_ready = True
    except Exception:
        return False
    return True


# ---------------------------------------------------------------- helpers
def _now():
    return datetime.utcnow()


def _creator_key():
    dev = (request.headers.get("X-Device-Id") or "").strip()
    return dev[:64] if re.match(r"^[A-Za-z0-9-]{16,64}$", dev) else (request.remote_addr or "unknown")[:64]


def _num(value, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def _is_live(ad):
    return ad.Status == "active" and ad.ExpiresAt and ad.ExpiresAt > _now()


def effective_status(ad):
    if ad.Status == "active" and (not ad.ExpiresAt or ad.ExpiresAt <= _now()):
        return "expired"
    return ad.Status


def _public_ad(ad, from_lat=None, from_lng=None):
    out = {
        "ad_id": ad.AdID, "name": ad.BusinessName, "category": ad.Category,
        "icon": CATEGORIES.get(ad.Category, CATEGORIES["other"])["icon"],
        "category_label": CATEGORIES.get(ad.Category, CATEGORIES["other"])["label"],
        "latitude": ad.Latitude, "longitude": ad.Longitude, "address": ad.Address or "",
        "phone": ad.Phone or "", "hours": ad.Hours or "", "description": ad.Description or "",
        "featured": ad.Plan == "featured",
    }
    if from_lat is not None:
        out["distance_m"] = int(round(distance_m(from_lat, from_lng, ad.Latitude, ad.Longitude)))
    return out


def _owner_view(ad):
    pays = AdPayment.query.filter_by(AdID=ad.AdID).order_by(AdPayment.PaymentID.desc()).all()
    return {
        "ad": {**_public_ad(ad), "email": ad.Email or "", "plan": ad.Plan},
        "status": effective_status(ad), "reject_reason": ad.RejectReason or "",
        "expires_at": ad.ExpiresAt.isoformat() if ad.ExpiresAt else None,
        "days_left": max(0, (ad.ExpiresAt - _now()).days) if ad.ExpiresAt else None,
        "stats": {"views": ad.Views or 0, "calls": ad.Calls or 0, "directions": ad.Directions or 0},
        "payments": [{"amount": p.AmountCentavos / 100.0, "status": p.Status, "provider": p.Provider, "method": p.Method or "",
                      "date": (p.PaidAt or p.CreatedAt).isoformat(), "reference": p.ProviderRef if p.Provider == "manual" else ""} for p in pays],
        "payment_mode": payment_mode(),
    }


def _manual_info(ad, amount_centavos):
    return {
        "mode": "manual",
        "gcash_number": os.environ.get("ROADSNAP_GCASH_NUMBER", ""),
        "gcash_name": os.environ.get("ROADSNAP_GCASH_NAME", ""),
        "amount": amount_centavos / 100.0,
        "note": f"Use ad number {ad.AdID} as the message when you send the payment.",
    }


def _return_base():
    configured = os.environ.get("ROADSNAP_PUBLIC_URL", "").strip().rstrip("/")
    if configured:
        return configured
    data = request.get_json(silent=True) or {}
    base = str(data.get("return_base") or "").strip().rstrip("/")
    if re.match(r"^https?://[A-Za-z0-9.\-:\[\]]+(/[A-Za-z0-9._~\-/]*)?$", base):
        return base
    return request.host_url.rstrip("/")


# ---------------------------------------------------------------- PayMongo
def _paymongo(method, path, payload=None):
    """Call the PayMongo API. Raises RuntimeError with a readable message."""
    import requests  # installed with ultralytics; imported here so ads work without it until a payment is made

    key = paymongo_key()
    try:
        resp = requests.request(method, f"https://api.paymongo.com/v1{path}", json=payload, auth=(key, ""),
                                headers={"Accept": "application/json"}, timeout=20)
    except requests.RequestException as err:
        raise RuntimeError("Could not reach PayMongo. Check the internet connection.") from err
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400:
        detail = ""
        try:
            detail = "; ".join(e.get("detail", "") for e in data.get("errors", []))
        except Exception:
            pass
        raise RuntimeError(f"PayMongo refused the request ({resp.status_code}). {detail}".strip())
    return data


def _create_checkout(ad, plan_key, amount_centavos):
    base = _return_base()
    methods = [m.strip() for m in os.environ.get("ROADSNAP_PAY_METHODS", "gcash,paymaya").split(",") if m.strip()]
    ref = f"AD{ad.AdID}-{int(time.time())}"
    page = f"{base}/advertise.html" if not base.endswith(".html") else base
    payload = {"data": {"attributes": {
        "line_items": [{"currency": "PHP", "amount": amount_centavos, "name": f"RoadSnap {plans()[plan_key]['label']} ad ({period_days()} days)", "quantity": 1}],
        "payment_method_types": methods,
        "description": f"RoadSnap sponsored pin: {ad.BusinessName}",
        "reference_number": ref,
        "send_email_receipt": False,
        "show_description": True,
        "show_line_items": True,
        "success_url": f"{page}?token={ad.Token}&paid=1",
        "cancel_url": f"{page}?token={ad.Token}&cancelled=1",
        "metadata": {"ad_id": str(ad.AdID), "plan": plan_key},
    }}}
    data = _paymongo("POST", "/checkout_sessions", payload)
    session_id = data["data"]["id"]
    url = data["data"]["attributes"]["checkout_url"]
    db.session.add(AdPayment(AdID=ad.AdID, Provider="paymongo", ProviderRef=session_id, AmountCentavos=amount_centavos,
                             Plan=plan_key, Status="created"))
    db.session.commit()
    return {"mode": "paymongo", "checkout_url": url}


def _payment_info(ad, plan_key=None):
    plan_key = plan_key or ad.Plan or "basic"
    amount = plans()[plan_key]["price"] * 100
    if payment_mode() == "paymongo":
        return _create_checkout(ad, plan_key, amount)
    return _manual_info(ad, amount)


def _session_is_paid(session):
    """Look at a Checkout Session object returned by PayMongo. Returns (paid, amount_centavos, method)."""
    attrs = (session.get("data") or session).get("attributes", {})
    best = None
    for p in attrs.get("payments") or []:
        pa = p.get("attributes", {})
        if pa.get("status") == "paid":
            src = (pa.get("source") or {}).get("type") or ""
            best = (True, int(pa.get("amount") or 0), src)
    if best:
        return best
    intent = (attrs.get("payment_intent") or {}).get("attributes", {})
    if intent.get("status") == "succeeded":
        return True, int(intent.get("amount") or 0), ""
    return False, 0, ""


def _apply_paid(payment, amount, method, when=None):
    """Mark a payment paid and open / extend the ad. Safe to call twice."""
    if payment.Status == "paid":
        return False
    ad = db.session.get(Ad, payment.AdID)
    if not ad:
        return False
    when = when or _now()
    payment.Status, payment.PaidAt = "paid", when
    payment.Method = method or payment.Method
    ad.PaidAt = when
    start = ad.ExpiresAt if ad.ExpiresAt and ad.ExpiresAt > when else when
    ad.ExpiresAt = start + timedelta(days=period_days())
    ad.Plan = payment.Plan or ad.Plan
    if ad.Status != "rejected":
        if ad.Approved or auto_approve():
            ad.Approved, ad.Status = True, "active"
        elif ad.Status in ("pending_payment", "paused", "pending_review"):
            ad.Status = "pending_review"
    db.session.commit()
    return True


def verify_session(session_id):
    """Ask PayMongo about one checkout session and apply the payment if it was really paid."""
    payment = AdPayment.query.filter_by(ProviderRef=session_id, Provider="paymongo").first()
    if not payment:
        return {"known": False}
    if payment.Status == "paid":
        return {"known": True, "paid": True}
    data = _paymongo("GET", f"/checkout_sessions/{session_id}")
    paid, amount, method = _session_is_paid(data)
    if paid and amount >= payment.AmountCentavos:
        _apply_paid(payment, amount, method)
        return {"known": True, "paid": True}
    return {"known": True, "paid": False}


def verify_signature(raw_body, header, secret, tolerance=600, now=None):
    """Paymongo-Signature: t=<timestamp>,te=<test signature>,li=<live signature>.
    The signature is HMAC-SHA256(secret, "<t>.<raw body>") in hex."""
    if not secret or not header:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    ts = parts.get("t", "")
    if not ts.isdigit():
        return False
    if tolerance and abs((now or time.time()) - int(ts)) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return any(sig and hmac.compare_digest(expected, sig) for sig in (parts.get("te"), parts.get("li")))


def _find_session_id(event):
    """Find the checkout session id in an event. Looks in the places PayMongo uses, without trusting the rest."""
    try:
        inner = event["data"]["attributes"]["data"]
        if str(inner.get("id", "")).startswith("cs_"):
            return inner["id"]
        attrs = inner.get("attributes", {})
        for key in ("checkout_session_id",):
            if str(attrs.get(key, "")).startswith("cs_"):
                return attrs[key]
    except (KeyError, TypeError, AttributeError):
        pass
    m = re.search(r"cs_[A-Za-z0-9]{10,}", json.dumps(event))
    return m.group(0) if m else None


# ---------------------------------------------------------------- public routes
def ads_config_view():
    """GET /api/reports/ads/config"""
    return jsonify({
        "categories": {k: v for k, v in CATEGORIES.items()}, "plans": plans(), "period_days": period_days(),
        "payment_mode": payment_mode(), "auto_approve": auto_approve(),
        "gcash_number": os.environ.get("ROADSNAP_GCASH_NUMBER", "") if payment_mode() == "manual" else "",
        "gcash_name": os.environ.get("ROADSNAP_GCASH_NAME", "") if payment_mode() == "manual" else "",
    })


def ads_list_view():
    """GET /api/reports/ads?lat=&lng=&radius=&categories=a,b&limit="""
    if not ensure_tables():
        return jsonify({"ads": []})
    lat, lng = _num(request.args.get("lat"), -90, 90), _num(request.args.get("lng"), -180, 180)
    if lat is None or lng is None:
        return jsonify({"error": "lat and lng are required"}), 400
    radius = _num(request.args.get("radius"), 100, NEARBY_MAX_M) or NEARBY_DEFAULT_M
    cats = [c for c in (request.args.get("categories") or "").split(",") if c in CATEGORIES]
    limit = int(_num(request.args.get("limit"), 1, 50) or 30)
    dlat = radius * 1.5 / 111320.0
    dlng = dlat / max(math.cos(math.radians(lat)), 0.1)
    q = Ad.query.filter(Ad.Status == "active", Ad.ExpiresAt > _now(),
                        Ad.Latitude.between(lat - dlat, lat + dlat), Ad.Longitude.between(lng - dlng, lng + dlng))
    if cats:
        q = q.filter(Ad.Category.in_(cats))
    out = [_public_ad(a, lat, lng) for a in q.all()]
    out = [a for a in out if a["distance_m"] <= radius]
    out.sort(key=lambda a: (not a["featured"], a["distance_m"]))
    return jsonify({"ads": out[:limit], "radius_m": int(radius)})


def ads_event_view(ad_id):
    """POST /api/reports/ads/<id>/event  {"kind": "view" | "call" | "directions"}"""
    if not ensure_tables():
        return jsonify({"ok": False}), 503
    kind = (request.get_json(silent=True) or {}).get("kind")
    col = {"view": Ad.Views, "call": Ad.Calls, "directions": Ad.Directions}.get(kind)
    if col is None:
        return jsonify({"error": "Unknown event"}), 400
    ad = db.session.get(Ad, ad_id)
    if not ad or not _is_live(ad):
        return jsonify({"ok": False}), 404
    Ad.query.filter_by(AdID=ad_id).update({col: db.func.coalesce(col, 0) + 1})
    db.session.commit()
    return jsonify({"ok": True})


def ads_create_view():
    """POST /api/reports/ads  -> create the ad (unpaid) and start the payment"""
    if not ensure_tables():
        return jsonify({"error": "Ads are not available right now."}), 503
    d = request.get_json(silent=True) or {}
    name = (d.get("business_name") or "").strip()
    category = d.get("category")
    plan = d.get("plan")
    lat, lng = _num(d.get("lat"), *PH_BOUNDS["lat"]), _num(d.get("lng"), *PH_BOUNDS["lng"])
    address = (d.get("address") or "").strip()[:120]
    phone = (d.get("phone") or "").strip()
    hours = (d.get("hours") or "").strip()[:40]
    desc = (d.get("description") or "").strip()[:120]
    email = (d.get("email") or "").strip()

    if not 3 <= len(name) <= 60:
        return jsonify({"error": "Business name must be 3 to 60 characters."}), 400
    if category not in CATEGORIES:
        return jsonify({"error": "Pick a business type."}), 400
    if plan not in plans():
        return jsonify({"error": "Pick a plan."}), 400
    if lat is None or lng is None:
        return jsonify({"error": "Place your shop's pin on the map (inside the Philippines)."}), 400
    if not phone or not PHONE_RE.match(phone):
        return jsonify({"error": "Enter a phone number riders can call, for example 09171234567."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Enter a valid email so we can reach you about your ad."}), 400
    for field in (name, address, hours, desc):
        if LINK_RE.search(field):
            return jsonify({"error": "Please don't put website links in the ad text."}), 400

    key = _creator_key()
    recent = Ad.query.filter(Ad.CreatorKey == key, Ad.CreatedAt >= _now() - timedelta(hours=1)).count()
    if recent >= MAX_NEW_PER_HOUR:
        return jsonify({"error": "Too many ads from this device. Try again later."}), 429

    ad = Ad(Token=secrets.token_hex(16), BusinessName=name, Category=category, Latitude=lat, Longitude=lng,
            Address=address, Phone=phone, Hours=hours, Description=desc, Email=email, Plan=plan,
            Status="pending_payment", CreatorKey=key, CreatedAt=_now())
    db.session.add(ad)
    db.session.commit()
    try:
        pay = _payment_info(ad, plan)
    except RuntimeError as err:
        return jsonify({"error": str(err), "token": ad.Token}), 502
    return jsonify({"token": ad.Token, "ad_id": ad.AdID, "pay": pay}), 201


def _by_token(token):
    if not ensure_tables() or not TOKEN_RE.match(token or ""):
        return None
    return Ad.query.filter_by(Token=token).first()


def ads_manage_view(token):
    """GET /api/reports/ads/manage/<token>"""
    ad = _by_token(token)
    if not ad:
        return jsonify({"error": "Ad not found"}), 404
    return jsonify(_owner_view(ad))


def ads_pay_view(token):
    """POST /api/reports/ads/manage/<token>/pay {plan?}  -> pay again (first payment retry or renewal)"""
    ad = _by_token(token)
    if not ad:
        return jsonify({"error": "Ad not found"}), 404
    plan = (request.get_json(silent=True) or {}).get("plan") or ad.Plan
    if plan not in plans():
        return jsonify({"error": "Pick a plan."}), 400
    if ad.Status == "rejected":
        return jsonify({"error": "This ad was rejected. Please create a new one."}), 400
    try:
        return jsonify({"pay": _payment_info(ad, plan)})
    except RuntimeError as err:
        return jsonify({"error": str(err)}), 502


def ads_verify_view(token):
    """POST /api/reports/ads/manage/<token>/verify  -> called when the owner comes back from the payment page"""
    ad = _by_token(token)
    if not ad:
        return jsonify({"error": "Ad not found"}), 404
    if payment_mode() == "paymongo":
        pending = AdPayment.query.filter_by(AdID=ad.AdID, Provider="paymongo", Status="created").all()
        for p in pending[-5:]:
            try:
                verify_session(p.ProviderRef)
            except RuntimeError:
                pass
        db.session.refresh(ad)
    return jsonify(_owner_view(ad))


def ads_manual_proof_view(token):
    """POST /api/reports/ads/manage/<token>/manual {reference, method}  -> owner says "I paid by GCash/Maya\""""
    ad = _by_token(token)
    if not ad:
        return jsonify({"error": "Ad not found"}), 404
    d = request.get_json(silent=True) or {}
    ref = (d.get("reference") or "").strip()
    method = d.get("method") if d.get("method") in ("gcash", "maya", "other") else "gcash"
    if not REF_RE.match(ref):
        return jsonify({"error": "Type the reference number from your GCash/Maya receipt (letters, numbers and dashes)."}), 400
    plan = d.get("plan") if d.get("plan") in plans() else ad.Plan
    if AdPayment.query.filter_by(ProviderRef=f"M-{ref.upper()}").first():
        return jsonify({"error": "That reference number was already sent."}), 409
    db.session.add(AdPayment(AdID=ad.AdID, Provider="manual", ProviderRef=f"M-{ref.upper()}",
                             AmountCentavos=plans()[plan]["price"] * 100, Plan=plan, Status="submitted", Method=method))
    db.session.commit()
    return jsonify(_owner_view(ad))


def ads_webhook_view():
    """POST /api/reports/ads/webhook  (PayMongo -> us). We only use it as a hint to go and check the session."""
    raw = request.get_data()
    secret = os.environ.get("ROADSNAP_PAYMONGO_WEBHOOK_SECRET", "")
    if not verify_signature(raw, request.headers.get("Paymongo-Signature", ""), secret):
        return jsonify({"error": "Bad signature"}), 401
    try:
        event = json.loads(raw.decode("utf-8"))
    except ValueError:
        return jsonify({"error": "Bad body"}), 400
    ev_type = (((event.get("data") or {}).get("attributes") or {}).get("type")) or ""
    if ev_type == "checkout_session.payment.paid" and ensure_tables():
        sid = _find_session_id(event)
        if sid:
            try:
                verify_session(sid)
            except RuntimeError:
                return jsonify({"error": "Could not confirm the payment yet"}), 503   # PayMongo will retry
    return jsonify({"ok": True})


# ---------------------------------------------------------------- admin routes (wrapped in admin_required by admin.py)
def admin_ads_list_view():
    """GET /api/admin/ads?status=all|needs_action|active"""
    if not ensure_tables():
        return jsonify({"ads": [], "summary": {}})
    ads = Ad.query.order_by(Ad.AdID.desc()).limit(300).all()
    pays = {}
    for p in AdPayment.query.order_by(AdPayment.PaymentID.desc()).all():
        pays.setdefault(p.AdID, []).append(p)
    rows, revenue, month_rev = [], 0, 0
    month_start = _now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    for p_list in pays.values():
        for p in p_list:
            if p.Status == "paid":
                revenue += p.AmountCentavos
                if p.PaidAt and p.PaidAt >= month_start:
                    month_rev += p.AmountCentavos
    for a in ads:
        plist = pays.get(a.AdID, [])
        submitted = [p for p in plist if p.Status == "submitted"]
        rows.append({
            **_public_ad(a), "email": a.Email or "", "plan": a.Plan, "status": effective_status(a),
            "raw_status": a.Status, "approved": bool(a.Approved), "reject_reason": a.RejectReason or "",
            "created_at": a.CreatedAt.isoformat() if a.CreatedAt else None,
            "expires_at": a.ExpiresAt.isoformat() if a.ExpiresAt else None,
            "stats": {"views": a.Views or 0, "calls": a.Calls or 0, "directions": a.Directions or 0},
            "paid_total": sum(p.AmountCentavos for p in plist if p.Status == "paid") / 100.0,
            "manual_pending": [{"payment_id": p.PaymentID, "reference": p.ProviderRef[2:], "method": p.Method, "amount": p.AmountCentavos / 100.0, "plan": p.Plan} for p in submitted],
            "needs_action": a.Status == "pending_review" or bool(submitted),
        })
    flt = request.args.get("status", "all")
    if flt == "needs_action":
        rows = [r for r in rows if r["needs_action"]]
    elif flt == "active":
        rows = [r for r in rows if r["status"] == "active"]
    summary = {
        "active": sum(1 for a in ads if effective_status(a) == "active"),
        "needs_action": sum(1 for a in ads if a.Status == "pending_review" or any(p.Status == "submitted" for p in pays.get(a.AdID, []))),
        "expired": sum(1 for a in ads if effective_status(a) == "expired"),
        "revenue_total": revenue / 100.0, "revenue_month": month_rev / 100.0, "payment_mode": payment_mode(),
    }
    return jsonify({"ads": rows, "summary": summary})


def admin_ads_update_view(ad_id):
    """PATCH /api/admin/ads/<id>  {action: approve|reject|pause|resume|mark_paid, reason?, payment_id?}"""
    if not ensure_tables():
        return jsonify({"error": "Not available"}), 503
    ad = db.session.get(Ad, ad_id)
    if not ad:
        return jsonify({"error": "Ad not found"}), 404
    d = request.get_json(silent=True) or {}
    action = d.get("action")
    if action == "approve":
        if not ad.PaidAt:
            return jsonify({"error": "This ad has not been paid yet."}), 400
        ad.Approved, ad.Status, ad.RejectReason = True, "active", None
    elif action == "reject":
        ad.Status, ad.Approved = "rejected", False
        ad.RejectReason = (d.get("reason") or "Rejected by the admin").strip()[:200]
    elif action == "pause":
        ad.Status = "paused"
    elif action == "resume":
        if not ad.PaidAt or not ad.ExpiresAt or ad.ExpiresAt <= _now():
            return jsonify({"error": "This ad has expired. It needs a new payment."}), 400
        ad.Status = "active"
    elif action == "mark_paid":
        pay = db.session.get(AdPayment, d.get("payment_id")) if d.get("payment_id") else None
        if not pay or pay.AdID != ad.AdID or pay.Status != "submitted":
            return jsonify({"error": "No submitted payment to confirm."}), 400
        _apply_paid(pay, pay.AmountCentavos, pay.Method)
    elif action == "reject_payment":
        pay = db.session.get(AdPayment, d.get("payment_id")) if d.get("payment_id") else None
        if not pay or pay.AdID != ad.AdID or pay.Status != "submitted":
            return jsonify({"error": "No submitted payment found."}), 400
        pay.Status = "failed"
    else:
        return jsonify({"error": "Unknown action"}), 400
    db.session.commit()
    return jsonify({"message": "Updated", "status": effective_status(ad)})


def admin_ads_export_view():
    """GET /api/admin/ads/export -> payments as CSV (for the books)"""
    if not ensure_tables():
        return Response("", mimetype="text/csv")
    names = {a.AdID: a.BusinessName for a in Ad.query.all()}
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Payment ID", "Ad ID", "Business", "Plan", "Amount (PHP)", "Status", "Provider", "Method", "Reference", "Created", "Paid"])
    for p in AdPayment.query.order_by(AdPayment.PaymentID).all():
        w.writerow([p.PaymentID, p.AdID, names.get(p.AdID, ""), p.Plan, p.AmountCentavos / 100.0, p.Status, p.Provider,
                    p.Method or "", p.ProviderRef, p.CreatedAt.isoformat() if p.CreatedAt else "", p.PaidAt.isoformat() if p.PaidAt else ""])
    return Response("﻿" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=roadsnap_ad_payments_{_now():%Y%m%d}.csv"})