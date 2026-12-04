# RoadSnap submit checker. Run from the backend folder:   python check_submit.py
# It sends one test report through the real app and prints the exact error, if any.
import io, sys, traceback

def step(msg):
    print("\n==> " + msg)

step("1/5 Starting the app (this loads every route file)")
try:
    from app import create_app, db
    app = create_app()
    app.config["PROPAGATE_EXCEPTIONS"] = True
    print("OK")
except Exception:
    print("FAILED. The server can't even start. This is the problem:\n")
    traceback.print_exc(); sys.exit(1)

step("2/5 Database")
try:
    with app.app_context():
        from app.models.models import Report
        print("OK, reports in database:", Report.query.count())
except Exception:
    print("FAILED. Database problem:\n"); traceback.print_exc(); sys.exit(1)

step("3/5 AI model")
try:
    import ultralytics, os
    print("ultralytics version:", ultralytics.__version__)
    with app.app_context():
        path = app.config["MODEL_PATH"]
        print("model path:", path, "| exists:", os.path.exists(path))
        from app.detection import _load_model
        m = _load_model()
        print("OK, classes:", list(m.names.values()))
except Exception:
    print("FAILED. The AI model can't load. This is the problem:\n"); traceback.print_exc(); sys.exit(1)

step("4/5 Sending a test report (grey photo, Cebu City)")
try:
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (640, 480), (120, 120, 120)).save(buf, "JPEG"); buf.seek(0)
    client = app.test_client()
    resp = client.post("/api/reports", data={
        "image": (buf, "test.jpg"), "latitude": "10.3157", "longitude": "123.8854",
        "location_source": "gps", "device_id": "check-submit-0000000000",
    }, content_type="multipart/form-data")
    print("HTTP status:", resp.status_code)
    body = resp.get_data(as_text=True)
    print(body[:400])
    ok = resp.status_code == 201
except Exception:
    print("FAILED. The submit crashed here. This is the problem:\n"); traceback.print_exc(); sys.exit(1)

step("5/5 Cleaning up the test report")
try:
    if ok:
        rid = resp.get_json()["report"]["report_id"]
        with app.app_context():
            from app.models.models import Report
            r = db.session.get(Report, rid)
            r.Status = "removed"; db.session.commit()
        print(f"Test report #{rid} marked as removed.")
except Exception:
    print("(couldn't clean up, you can delete the test report in the admin page)")
print("\nRESULT:", "submit works on this computer" if ok else "submit returned an error, see above")