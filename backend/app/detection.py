import os
import random
from flask import current_app

from app.guidance import friendly_damage_type

_model_cache = None

# When a photo has more than one kind of damage, report the most dangerous one.
# A pothole beats uneven ground even if the model is a little less sure of it.
# score = confidence * weight, so a weak pothole still loses to a very sure
# uneven box, but a close call goes to the pothole.
DANGER_WEIGHT = {
    "pothole": 1.3,
    "alligator crack": 1.0,
    "transverse crack": 0.9,
    "longitudinal crack": 0.9,
    "uneven road surface": 0.85,
}

# How much of the photo the damage covers decides severity.
# area = width * height of the box, as a fraction of the whole photo (0 to 1).
# Tunable from .env if the levels feel wrong:
#   ROADSNAP_SEV_SEVERE   (default 0.18)  at or above this = Severe
#   ROADSNAP_SEV_MODERATE (default 0.06)  at or above this = Moderate


def _load_model():
    global _model_cache
    if _model_cache is not None:
        return _model_cache
    from ultralytics import YOLO
    model_path = current_app.config["MODEL_PATH"]
    _model_cache = YOLO(model_path)
    return _model_cache


def _severity_from_area(area, damage_type):
    """
    Severity from how much of the photo the damage covers.
    Uneven ground is capped at Moderate: it is a ride-quality and slip hazard,
    not a hole a wheel can drop into.
    """
    severe = float(os.getenv("ROADSNAP_SEV_SEVERE", 0.18))
    moderate = float(os.getenv("ROADSNAP_SEV_MODERATE", 0.06))
    if area >= severe:
        level = "Severe"
    elif area >= moderate:
        level = "Moderate"
    else:
        level = "Minor"
    if damage_type == "uneven road surface" and level == "Severe":
        level = "Moderate"
    return level


def _severity_from_confidence(confidence):
    """Only used by the no-model demo fallback below."""
    if confidence >= 0.75:
        return "Severe"
    elif confidence >= 0.5:
        return "Moderate"
    return "Minor"


def run_detection(image_path):
    model_path = current_app.config["MODEL_PATH"]

    if os.path.exists(model_path):
        model = _load_model()
        # Tunable from .env without touching code:
        #   ROADSNAP_CONF  = minimum confidence (lower = catches more, more false alarms)
        #   ROADSNAP_IMGSZ = inference image size (bigger helps with small damage)
        conf = float(os.getenv("ROADSNAP_CONF", current_app.config["DETECTION_CONFIDENCE_THRESHOLD"]))
        imgsz = int(os.getenv("ROADSNAP_IMGSZ", 640))
        results = model.predict(
            source=image_path,
            conf=conf,
            imgsz=imgsz,
            verbose=False,
        )
        result = results[0]
        if len(result.boxes) == 0:
            return {"damage_type": "none", "severity": "None", "confidence": 0.0}

        # Class names come from the model file itself (D00..D40, uneven), so a
        # model with a different class order still works without changes here.
        boxes = []
        for b in result.boxes:
            name = friendly_damage_type(model.names[int(b.cls[0])])
            boxes.append((name, float(b.conf[0]), b))

        def score(item):
            name, c, _ = item
            return c * DANGER_WEIGHT.get(name, 1.0)

        damage_type, confidence, best_box = max(boxes, key=score)

        # Total area covered by this kind of damage (several potholes in one
        # photo add up), capped at the whole photo.
        area = 0.0
        for name, _, b in boxes:
            if name == damage_type:
                _, _, bw, bh = [float(v) for v in b.xywhn[0]]
                area += bw * bh
        area = min(area, 1.0)

        x, y, w, h = [float(v) for v in best_box.xywhn[0]]
        return {
            "damage_type": damage_type,
            "severity": _severity_from_area(area, damage_type),
            "confidence": round(confidence, 3),
            "box": f"{x:.6f} {y:.6f} {w:.6f} {h:.6f}",  # kept so the admin can export YOLO labels
        }
    else:
        damage_type = random.choice(["pothole", "uneven road surface", "surface wear"])
        confidence = round(random.uniform(0.45, 0.95), 3)
        return {
            "damage_type": damage_type,
            "severity": _severity_from_confidence(confidence),
            "confidence": confidence,
        }