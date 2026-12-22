import os, sqlite3, uuid, secrets
from datetime import datetime
from functools import wraps
from flask import Flask, g, render_template, request, redirect, url_for, session, jsonify, flash, abort
from ai_engine import analyze

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("CIVICAI_DB", os.path.join(BASE, "civicai.db"))
UPLOADS = os.path.join(BASE, "static", "uploads")
os.makedirs(UPLOADS, exist_ok=True)
STATUSES = ["Submitted", "Assigned", "In Progress", "Resolved"]
DEPTS = ["Roads & Infrastructure", "Solid Waste Management", "Water Supply & Sewerage", "Electricity / Street Lighting", "General Administration"]
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin123")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-in-production")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS complaints(
 id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT, email TEXT, description TEXT,
 category TEXT, priority TEXT, department TEXT, status TEXT, confidence REAL,
 lat REAL, lng REAL, address TEXT, image TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS notifications(
 id INTEGER PRIMARY KEY AUTOINCREMENT, complaint_id INTEGER, message TEXT, created_at TEXT);
"""

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
        g.db.executescript(SCHEMA)
    return g.db

@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d: d.close()

def now(): return datetime.now().strftime("%Y-%m-%d %H:%M")

def notify(cid, msg):
    db().execute("INSERT INTO notifications(complaint_id,message,created_at) VALUES(?,?,?)", (cid, msg, now()))

def admin_required(f):
    @wraps(f)
    def w(*a, **k):
        if not session.get("admin"): return redirect(url_for("admin_login"))
        return f(*a, **k)
    return w

@app.route("/")
def index():
    q = db().execute
    stats = {
        "total": q("SELECT COUNT(*) FROM complaints").fetchone()[0],
        "resolved": q("SELECT COUNT(*) FROM complaints WHERE status='Resolved'").fetchone()[0],
        "progress": q("SELECT COUNT(*) FROM complaints WHERE status IN ('Assigned','In Progress')").fetchone()[0],
        "high": q("SELECT COUNT(*) FROM complaints WHERE priority='High' AND status!='Resolved'").fetchone()[0],
    }
    recent = q("SELECT * FROM complaints ORDER BY id DESC LIMIT 5").fetchall()
    return render_template("index.html", stats=stats, recent=recent)

@app.route("/api/analyze", methods=["POST"])
def api_analyze():
    return jsonify(analyze((request.json or {}).get("description", "")))

@app.route("/report", methods=["GET", "POST"])
def report():
    if request.method == "POST":
        desc = request.form.get("description", "").strip()
        if len(desc) < 10:
            flash("Please describe the issue in at least 10 characters.")
            return render_template("report.html"), 400
        img_name, img_path = None, None
        f = request.files.get("image")
        if f and f.filename:
            ext = os.path.splitext(f.filename)[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp"):
                flash("Only JPG, PNG or WEBP images are allowed.")
                return render_template("report.html"), 400
            img_name = uuid.uuid4().hex + ext
            img_path = os.path.join(UPLOADS, img_name)
            f.save(img_path)
        r = analyze(desc, img_path)
        code = "CIV-" + secrets.token_hex(3).upper()
        lat = request.form.get("lat", type=float); lng = request.form.get("lng", type=float)
        cur = db().execute(
            "INSERT INTO complaints(code,name,email,description,category,priority,department,status,confidence,lat,lng,address,image,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (code, request.form.get("name", "").strip(), request.form.get("email", "").strip(), desc,
             r["category"], r["priority"], r["department"], "Assigned", r["confidence"],
             lat, lng, request.form.get("address", "").strip(), img_name, now(), now()))
        notify(cur.lastrowid, "Complaint registered. AI classified it as %s (%s priority)." % (r["category"], r["priority"]))
        notify(cur.lastrowid, "Automatically assigned to %s." % r["department"])
        db().commit()
        return redirect("/track/" + code)
    return render_template("report.html")

@app.route("/track", methods=["GET", "POST"])
@app.route("/track/<code>")
def track(code=None):
    code = (code or request.form.get("code", "")).strip().upper()
    if not code: return render_template("track.html", c=None)
    c = db().execute("SELECT * FROM complaints WHERE code=?", (code,)).fetchone()
    if not c:
        flash("No complaint found with ID " + code)
        return render_template("track.html", c=None)
    notes = db().execute("SELECT * FROM notifications WHERE complaint_id=? ORDER BY id DESC", (c["id"],)).fetchall()
    return render_template("track.html", c=c, notes=notes, statuses=STATUSES)

@app.route("/map")
def map_view(): return render_template("map.html")

@app.route("/api/complaints")
def api_complaints():
    rows = db().execute("SELECT code,category,priority,status,description,address,lat,lng FROM complaints WHERE lat IS NOT NULL").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("username") == ADMIN_USER and request.form.get("password") == ADMIN_PASS:
            session["admin"] = True
            return redirect(url_for("admin"))
        flash("Invalid credentials.")
    return render_template("login.html")

@app.route("/admin/logout")
def admin_logout():
    session.clear(); return redirect(url_for("index"))

@app.route("/admin")
@admin_required
def admin():
    where, args = [], []
    for k in ("status", "priority", "category", "department"):
        v = request.args.get(k)
        if v: where.append(k + "=?"); args.append(v)
    sql = "SELECT * FROM complaints" + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY CASE priority WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END, id DESC"
    rows = db().execute(sql, args).fetchall()
    cats = [r[0] for r in db().execute("SELECT DISTINCT category FROM complaints")]
    return render_template("admin.html", rows=rows, statuses=STATUSES, depts=DEPTS, cats=cats, f=request.args)

@app.route("/admin/update/<int:cid>", methods=["POST"])
@admin_required
def admin_update(cid):
    c = db().execute("SELECT * FROM complaints WHERE id=?", (cid,)).fetchone() or abort(404)
    status, dept = request.form.get("status"), request.form.get("department")
    if status not in STATUSES or dept not in DEPTS: abort(400)
    db().execute("UPDATE complaints SET status=?,department=?,updated_at=? WHERE id=?", (status, dept, now(), cid))
    if status != c["status"]: notify(cid, "Status updated to: " + status)
    if dept != c["department"]: notify(cid, "Reassigned to " + dept + ".")
    db().commit()
    return redirect(request.referrer or url_for("admin"))

if __name__ == "__main__":
    app.run(debug=False, port=5000)
