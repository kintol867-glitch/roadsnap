"""In-system retraining: build the training set from the Dataset page selection, train in the
background, compare with the live model, then install (with backup) or roll back.

Nothing here changes the database. Files live next to the model:
    model/retrain_status.json     progress of the current / last job
    model/retrain_work/           the training set and training output of the last job
    model/roadsnap_candidate_*.pt new model waiting for approval
    model/roadsnap_backup_*.pt    older live models (used by Roll back)
"""
import json
import os
import random
import shutil
import subprocess
import sys
from datetime import datetime, timedelta

from flask import current_app, jsonify, request

from app.models.models import Report

PRESETS = {
    "quick": {"label": "Quick demo", "epochs": 3, "imgsz": 416, "max_images": 60, "batch": 8, "patience": 5},
    "standard": {"label": "Standard", "epochs": 30, "imgsz": 640, "max_images": 400, "batch": 8, "patience": 15},
    "full": {"label": "Full (best on a GPU)", "epochs": 100, "imgsz": 640, "max_images": 0, "batch": 16, "patience": 30},
}
MIN_READY = 6          # photos with a box (or marked background) needed to train
STALE_AFTER = timedelta(minutes=10)

_proc = {"handle": None}


# ---------------------------------------------------------------- paths / small helpers
def _model_path():
    return current_app.config.get("MODEL_PATH") or ""


def _model_dir():
    return os.path.dirname(_model_path()) or "model"


def _status_path():
    return os.path.join(_model_dir(), "retrain_status.json")


def _work_dir():
    return os.path.join(_model_dir(), "retrain_work")


def _cancel_flag():
    return os.path.join(_model_dir(), "retrain_cancel.flag")


def _read_status():
    try:
        with open(_status_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"state": "idle"}
    if data.get("state") in ("preparing", "training", "evaluating"):
        try:
            beat = datetime.fromisoformat(data.get("updated_at"))
            if datetime.utcnow() - beat > STALE_AFTER:
                data["state"] = "failed"
                data["error"] = "The training stopped responding (server restarted or ran out of memory)."
        except (TypeError, ValueError):
            pass
    return data


def _write_status(data):
    data["updated_at"] = datetime.utcnow().isoformat(timespec="seconds")
    os.makedirs(_model_dir(), exist_ok=True)
    tmp = _status_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, _status_path())


def _log_event(event):
    path = os.path.join(_model_dir(), "retrain_log.json")
    try:
        with open(path, encoding="utf-8") as fh:
            log = json.load(fh)
        if not isinstance(log, list):
            log = []
    except (OSError, ValueError):
        log = []
    log.append(event)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(log[-200:], fh, indent=2)
    except OSError:
        pass


def _find_detection_module():
    for mod in list(sys.modules.values()):
        if mod and hasattr(mod, "_model_cache") and hasattr(mod, "run_detection"):
            return mod
    return None


def _reset_live_model():
    """Make the website load the (new) model file on the next detection."""
    mod = _find_detection_module()
    if mod is not None:
        mod._model_cache = None


def _live_model_names():
    """Class names of the live model, {id: name}. Loads it through the app's own loader."""
    mod = _find_detection_module()
    if mod is not None and os.path.exists(_model_path()):
        try:
            return dict(mod._load_model().names)
        except Exception:
            pass
    from ultralytics import YOLO
    return dict(YOLO(_model_path()).names)


def _device():
    try:
        import torch
        return "0" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def _backups():
    try:
        names = sorted(n for n in os.listdir(_model_dir()) if n.startswith("roadsnap_backup_") and n.endswith(".pt"))
    except OSError:
        return []
    return names


# ---------------------------------------------------------------- training set
def _selected_photos(names_lower):
    """Photos picked on the Dataset page that can be used right now.

    Returns (items, skipped) where items are dicts {report_id, src, class_name, label}.
    """
    upload_folder = current_app.config["UPLOAD_FOLDER"]
    items, skipped = [], {"no_box": 0, "unknown_class": 0, "missing_file": 0}
    for r in Report.query.filter_by(TrainingUse=True).order_by(Report.ReportID.asc()).all():
        if not r.images or not r.TrainingClass:
            continue
        src = os.path.join(upload_folder, os.path.basename(r.images[0].FilePath))
        if not os.path.exists(src):
            skipped["missing_file"] += 1
            continue
        cls = (r.TrainingClass or "").strip()
        if cls.lower() == "background":
            items.append({"report_id": r.ReportID, "src": src, "class_name": "background", "label": ""})
            continue
        if cls.lower() not in names_lower:
            skipped["unknown_class"] += 1
            continue
        if not r.AiBox:
            skipped["no_box"] += 1
            continue
        items.append({"report_id": r.ReportID, "src": src, "class_name": cls, "label": f"{names_lower[cls.lower()]} {r.AiBox}\n"})
    return items, skipped


def _readiness():
    try:
        names = _live_model_names()
    except Exception as err:
        return {"ok": False, "reason": f"The live model could not be read ({err}).", "ready": 0}
    names_lower = {v.lower(): k for k, v in names.items()}
    items, skipped = _selected_photos(names_lower)
    per_class = {}
    for it in items:
        per_class[it["class_name"]] = per_class.get(it["class_name"], 0) + 1
    return {
        "ok": len(items) >= MIN_READY,
        "ready": len(items),
        "needed": MIN_READY,
        "per_class": per_class,
        "skipped": skipped,
        "classes": [names[k] for k in sorted(names)],
        "reason": None if len(items) >= MIN_READY else f"Select at least {MIN_READY} photos with a box on the Dataset page (found {len(items)}).",
    }


def _build_dataset(folder, items, max_images):
    rng = random.Random(0)
    items = list(items)
    rng.shuffle(items)
    if max_images and len(items) > max_images:
        items = items[:max_images]
    items.sort(key=lambda i: i["report_id"])
    val_ids = {it["report_id"] for k, it in enumerate(items) if len(items) >= 5 and k % 5 == 4}
    if not val_ids:
        val_ids = {items[-1]["report_id"]}
    counts = {"train": 0, "val": 0}
    for split in ("train", "val"):
        os.makedirs(os.path.join(folder, "images", split), exist_ok=True)
        os.makedirs(os.path.join(folder, "labels", split), exist_ok=True)
    for it in items:
        split = "val" if it["report_id"] in val_ids else "train"
        ext = os.path.splitext(it["src"])[1].lower() or ".jpg"
        name = f"report_{it['report_id']}"
        shutil.copy2(it["src"], os.path.join(folder, "images", split, name + ext))
        with open(os.path.join(folder, "labels", split, name + ".txt"), "w", encoding="utf-8") as fh:
            fh.write(it["label"])
        counts[split] += 1
    return counts, items


# ---------------------------------------------------------------- routes
def retrain_status_view():
    """GET /api/admin/retrain  -> job status + whether a job could start now"""
    data = _read_status()
    data["readiness"] = _readiness() if data.get("state") not in ("preparing", "training", "evaluating") else None
    data["presets"] = PRESETS
    data["device"] = _device()
    data["backups"] = _backups()
    try:
        with open(os.path.join(_model_dir(), "retrain_log.json"), encoding="utf-8") as fh:
            log = json.load(fh)
        data["history"] = [e for e in reversed(log if isinstance(log, list) else []) if e.get("type") in ("retrained", "rollback")][:8]
    except (OSError, ValueError):
        data["history"] = []
    return jsonify(data)


def retrain_start_view():
    """POST /api/admin/retrain/start  {"preset": "quick" | "standard" | "full"}"""
    if _read_status().get("state") in ("preparing", "training", "evaluating"):
        return jsonify({"error": "A retraining job is already running."}), 409
    preset_key = (request.get_json(silent=True) or {}).get("preset", "quick")
    preset = PRESETS.get(preset_key)
    if not preset:
        return jsonify({"error": "Unknown preset."}), 400
    if not os.path.exists(_model_path()):
        return jsonify({"error": "There is no live model file to improve yet."}), 400

    ready = _readiness()
    if not ready["ok"]:
        return jsonify({"error": ready["reason"]}), 400

    names = _live_model_names()
    names_lower = {v.lower(): k for k, v in names.items()}
    items, skipped = _selected_photos(names_lower)

    work = _work_dir()
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)
    try:
        os.remove(_cancel_flag())
    except OSError:
        pass

    _write_status({"state": "preparing", "message": "Preparing the training photos...", "preset": preset_key,
                   "started_at": datetime.utcnow().isoformat(timespec="seconds"), "epoch": 0, "epochs": preset["epochs"]})
    counts, used = _build_dataset(work, items, preset["max_images"])
    with open(os.path.join(work, "data.yaml"), "w", encoding="utf-8") as fh:
        fh.write("path: %s\ntrain: images/train\nval: images/val\nnc: %d\nnames: [%s]\n" % (
            work.replace("\\", "/"), len(names), ", ".join(f"'{names[k]}'" for k in sorted(names))))
    device = _device()
    job = {**preset, "base_model": _model_path(), "model_dir": _model_dir(), "status_path": _status_path(),
           "cancel_flag": _cancel_flag(), "device": device}
    with open(os.path.join(work, "job.json"), "w", encoding="utf-8") as fh:
        json.dump(job, fh, indent=2)

    cwd = os.path.dirname(current_app.root_path)  # the backend folder, so "app.retrain_worker" imports
    log = open(os.path.join(work, "train.log"), "w", encoding="utf-8")
    try:
        _proc["handle"] = subprocess.Popen([sys.executable, "-m", "app.retrain_worker", work], cwd=cwd,
                                           stdout=log, stderr=subprocess.STDOUT)
    except OSError as err:
        _write_status({"state": "failed", "error": str(err), "message": "Could not start the training."})
        return jsonify({"error": f"Could not start the training: {err}"}), 500

    _write_status({"state": "training", "message": "Starting...", "preset": preset_key, "epoch": 0, "epochs": preset["epochs"],
                   "started_at": datetime.utcnow().isoformat(timespec="seconds"), "device": device,
                   "dataset": {"train": counts["train"], "val": counts["val"], "used": len(used), "skipped": skipped}})
    return jsonify({"message": "Retraining started", "dataset": counts})


def retrain_cancel_view():
    """POST /api/admin/retrain/cancel"""
    if _read_status().get("state") not in ("preparing", "training", "evaluating"):
        return jsonify({"error": "Nothing is running."}), 400
    with open(_cancel_flag(), "w") as fh:
        fh.write("stop")
    return jsonify({"message": "Stopping after the current step..."})


def _install(source_name, note):
    """Put <source_name> live. The model that was live is saved as a new backup first."""
    live = _model_path()
    source = os.path.join(_model_dir(), source_name)
    tmp = live + ".new"
    shutil.copy2(source, tmp)                      # copy first, so a backup made below can never replace the source
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
    if os.path.exists(live):
        shutil.copy2(live, os.path.join(_model_dir(), f"roadsnap_backup_{stamp}.pt"))
    os.replace(tmp, live)
    _reset_live_model()
    return stamp


def retrain_install_view():
    """POST /api/admin/retrain/install  -> put the new model live (the old one is backed up)"""
    st = _read_status()
    cand = (st.get("candidate") or {}).get("file")
    if st.get("state") != "done" or not cand or os.path.basename(cand) != cand or not os.path.exists(os.path.join(_model_dir(), cand)):
        return jsonify({"error": "There is no finished model waiting to be installed."}), 400
    _install(cand, "retrained in the system")
    _log_event({"type": "retrained", "date": datetime.utcnow().isoformat(timespec="seconds"),
                "note": "Retrained inside the system", "map50": st["candidate"]["map50"]})
    st.update(state="installed", message="The new model is live. The old one was saved as a backup.")
    _write_status(st)
    return jsonify({"message": st["message"]})


def retrain_discard_view():
    """POST /api/admin/retrain/discard"""
    st = _read_status()
    cand = (st.get("candidate") or {}).get("file")
    if cand and os.path.basename(cand) == cand:
        try:
            os.remove(os.path.join(_model_dir(), cand))
        except OSError:
            pass
    st.update(state="idle", message="Discarded. The live model was not changed.")
    st.pop("candidate", None)
    _write_status(st)
    return jsonify({"message": st["message"]})


def retrain_rollback_view():
    """POST /api/admin/retrain/rollback -> go back to the newest backup"""
    backups = _backups()
    if not backups:
        return jsonify({"error": "There is no backup to go back to."}), 400
    _install(backups[-1], "rollback")
    _log_event({"type": "rollback", "date": datetime.utcnow().isoformat(timespec="seconds"), "note": f"Restored {backups[-1]}"})
    return jsonify({"message": f"Restored the previous model ({backups[-1]})."})