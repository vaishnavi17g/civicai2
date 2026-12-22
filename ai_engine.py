"""CivicAI engine: issue classification, priority prediction, department routing.
Text rules are the primary signal. If OpenCV is installed, a simple image-colour
heuristic is used only as a low-confidence fallback. Replace analyze() with a
trained ML model later; keep the same return shape."""
import re

RULES = {
    "Pothole / Damaged Road": (["pothole", "road", "crack", "asphalt", "pit", "speed breaker", "footpath", "pavement"], "Roads & Infrastructure", 1),
    "Garbage Accumulation": (["garbage", "trash", "waste", "dump", "litter", "rubbish", "dustbin", "stink", "smell"], "Solid Waste Management", 1),
    "Water Leakage": (["water", "leak", "pipe", "burst", "tap", "supply", "overflow", "flood"], "Water Supply & Sewerage", 1),
    "Streetlight Failure": (["streetlight", "street light", "lamp", "light", "dark", "bulb", "pole"], "Electricity / Street Lighting", 1),
    "Drainage / Sewage": (["drain", "drainage", "sewage", "sewer", "manhole", "clog", "blocked"], "Water Supply & Sewerage", 1),
}
HIGH = ["accident", "danger", "dangerous", "burst", "flood", "live wire", "sparks", "school", "hospital", "deep", "injury", "urgent", "children", "open manhole"]
LOW = ["small", "minor", "slight", "little"]

def _hits(text, words):
    return sum(1 for w in words if re.search(r"\b" + re.escape(w), text))

def _image_hint(path):
    try:
        import cv2
        img = cv2.imread(path)
        if img is None:
            return None
        hsv = cv2.cvtColor(cv2.resize(img, (128, 128)), cv2.COLOR_BGR2HSV)
        grey_dark = ((hsv[..., 1] < 50) & (hsv[..., 2] < 140)).mean()
        return "Pothole / Damaged Road" if grey_dark > 0.5 else None
    except Exception:
        return None

def analyze(description, image_path=None):
    text = (description or "").lower()
    scores = {c: _hits(text, r[0]) for c, r in RULES.items()}
    cat, best = max(scores.items(), key=lambda kv: kv[1])
    conf = min(0.95, 0.5 + 0.15 * best) if best else 0.0
    if not best:
        hint = _image_hint(image_path) if image_path else None
        cat, conf = (hint, 0.3) if hint else ("Other", 0.2)
    base = RULES[cat][2] if cat in RULES else 0
    pts = base + 2 * _hits(text, HIGH) - _hits(text, LOW)
    priority = "High" if pts >= 3 else "Medium" if pts >= 1 else "Low"
    dept = RULES[cat][1] if cat in RULES else "General Administration"
    return {"category": cat, "priority": priority, "department": dept, "confidence": round(conf, 2)}
