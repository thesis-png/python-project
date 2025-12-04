import sqlite3
import time
import datetime
import io
import csv
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, jsonify, send_file, abort
)
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter

app = Flask(__name__)
app.secret_key = "1951"

# ---------- Configuration ----------
ADMIN_USERNAME = "utk"
ADMIN_PASSWORD = "2006"   # change on deployment

DB_PATH = "database.db"

# ---------- Timer state (simple single-process implementation) ----------
# Note: this is server-process global; for multi-process deployments you'd want per-user timers stored
is_running = False
start_time = 0.0
elapsed_time = 0.0
current_subject = ""
current_user_id_for_timer = None

# ---------- Database helpers ----------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        start_time TEXT,
        end_time TEXT,
        duration TEXT,        -- stored as HH:MM:SS
        subject TEXT,
        topics TEXT,
        date TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )
    """)
    conn.commit()
    conn.close()

init_db()

# ---------- Helpers ----------
def hhmmss_from_seconds(sec: int) -> str:
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02}:{m:02}:{s:02}"

def seconds_from_hhmmss(hhmmss: str) -> int:
    parts = hhmmss.split(":")
    if len(parts) != 3:
        return 0
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])

def current_iso():
    return datetime.datetime.now().isoformat()

# ---------- Auth routes ----------
@app.route("/register", methods=["GET","POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username","").strip()
        password = request.form.get("password","")
        if not username or not password:
            return render_template("register.html", error="Username and password required.")
        conn = get_db()
        c = conn.cursor()
        try:
            c.execute("INSERT INTO users (username, password_hash) VALUES (?,?)",
                      (username, generate_password_hash(password)))
            conn.commit()
            conn.close()
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            conn.close()
            return render_template("register.html", error="Username already taken.")
    return render_template("register.html")

@app.route("/", methods=["GET","POST"])
@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username","").strip()
        password = request.form.get("password","")
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE username = ?", (username,))
        user = c.fetchone()
        conn.close()
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            return redirect(url_for("dashboard"))
        return render_template("login.html", error="Invalid username or password.")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ---------- Admin login (separate) ----------
@app.route("/admin_login", methods=["GET","POST"])
def admin_login():
    if request.method == "POST":
        username = request.form.get("username","")
        password = request.form.get("password","")
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        return render_template("admin_login.html", error="Invalid admin credentials.")
    return render_template("admin_login.html")

@app.route("/admin_logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("admin_login"))

def admin_required(fn):
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    wrapper.__name__ = fn.__name__
    return wrapper

# ---------- User dashboard ----------
@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return render_template("dashboard.html", username=session.get("username"))

# ---------- Timer endpoints ----------
@app.route("/start", methods=["POST"])
def start():
    global is_running, start_time, elapsed_time, current_subject, current_user_id_for_timer

    if "user_id" not in session:
        return jsonify(error="not_authenticated"), 401

    data = request.get_json() or {}
    subject = data.get("subject", "").strip()
    if not subject:
        return jsonify(error="subject_required"), 400

    # If another user's timer is running on this server process, we reject (simple safeguard)
    if is_running and current_user_id_for_timer is not None and current_user_id_for_timer != session["user_id"]:
        return jsonify(error="server_busy"), 409

    current_subject = subject
    current_user_id_for_timer = session["user_id"]
    elapsed_time = 0.0
    start_time = time.time()
    is_running = True
    session_start_iso = current_iso()
    return jsonify(status="started", start_time=session_start_iso)

@app.route("/pause", methods=["POST"])
def pause():
    global is_running, elapsed_time, start_time
    if not is_running:
        return jsonify(status="not_running")
    elapsed_time += time.time() - start_time
    is_running = False
    return jsonify(status="paused")

@app.route("/resume", methods=["POST"])
def resume():
    global is_running, start_time
    if is_running:
        return jsonify(status="already_running")
    start_time = time.time()
    is_running = True
    return jsonify(status="resumed")

@app.route("/stop", methods=["POST"])
def stop():
    global is_running, elapsed_time, start_time, current_subject, current_user_id_for_timer
    if "user_id" not in session:
        return jsonify(error="not_authenticated"), 401

    if current_user_id_for_timer != session["user_id"] and current_user_id_for_timer is not None:
        # guard: user trying to stop a timer that is not theirs on this server instance
        return jsonify(error="not_your_timer"), 403

    if not (is_running or elapsed_time > 0):
        return jsonify(error="no_active_session"), 400

    # finalize time
    if is_running:
        elapsed_time += time.time() - start_time
    is_running = False

    total_seconds = int(round(elapsed_time))
    duration_str = hhmmss_from_seconds(total_seconds)
    topics = (request.get_json() or {}).get("topics", "").strip()
    start_iso = current_iso()
    end_iso = current_iso()
    date_str = datetime.date.today().isoformat()

    # save to DB with user_id from session
    conn = get_db()
    c = conn.cursor()
    c.execute("""INSERT INTO sessions (user_id, start_time, end_time, duration, subject, topics, date)
                 VALUES (?,?,?,?,?,?,?)""",
              (session["user_id"], start_iso, end_iso, duration_str, current_subject, topics, date_str))
    conn.commit()
    conn.close()

    # reset timer state
    elapsed_time = 0.0
    start_time = 0.0
    current_subject = ""
    current_user_id_for_timer = None

    return jsonify(status="stopped", total_time=duration_str)

@app.route("/time")
def get_time():
    if "user_id" not in session:
        return jsonify(error="not_authenticated"), 401

    if is_running and current_user_id_for_timer == session["user_id"]:
        current = elapsed_time + (time.time() - start_time)
    else:
        current = elapsed_time
    return jsonify(time=hhmmss_from_seconds(int(round(current))))

# ---------- API for user sessions (for charts/tables) ----------
@app.route("/api/sessions")
def api_sessions():
    if "user_id" not in session:
        return jsonify([])

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, subject, duration, topics, date FROM sessions WHERE user_id=? ORDER BY id DESC",
              (session["user_id"],))
    rows = c.fetchall()
    conn.close()
    result = [dict(id=r["id"], subject=r["subject"], duration=r["duration"], topics=r["topics"], date=r["date"]) for r in rows]
    return jsonify(result)

# ---------- CSV download for current user ----------
@app.route("/download_csv")
def download_csv():
    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, start_time, end_time, subject, duration, topics, date FROM sessions WHERE user_id=? ORDER BY date DESC",
              (session["user_id"],))
    rows = c.fetchall()
    conn.close()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id","start_time","end_time","subject","duration","topics","date"])
    for r in rows:
        writer.writerow([r["id"], r["start_time"], r["end_time"], r["subject"], r["duration"], r["topics"], r["date"]])
    buffer.seek(0)
    mem = io.BytesIO()
    mem.write(buffer.getvalue().encode("utf-8"))
    mem.seek(0)
    filename = f"sessions_user_{session['user_id']}.csv"
    return send_file(mem, as_attachment=True, download_name=filename, mimetype="text/csv")

# ---------- Admin dashboard ----------
@app.route("/admin_dashboard")
@admin_required
def admin_dashboard():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, username FROM users ORDER BY id")
    users = c.fetchall()
    c.execute("SELECT s.id, s.user_id, u.username, s.subject, s.duration, s.topics, s.date FROM sessions s JOIN users u ON s.user_id=u.id ORDER BY s.id DESC")
    sessions = c.fetchall()
    conn.close()
    return render_template("admin_dashboard.html", users=users, sessions=sessions)

# ---------- Admin CSV (all sessions) ----------
@app.route("/admin/download_all_csv")
@admin_required
def admin_download_all_csv():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT s.id, u.username, s.start_time, s.end_time, s.subject, s.duration, s.topics, s.date FROM sessions s JOIN users u ON s.user_id=u.id ORDER BY s.id DESC")
    rows = c.fetchall()
    conn.close()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id","username","start_time","end_time","subject","duration","topics","date"])
    for r in rows:
        writer.writerow([r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]])
    buffer.seek(0)
    mem = io.BytesIO()
    mem.write(buffer.getvalue().encode("utf-8"))
    mem.seek(0)
    return send_file(mem, as_attachment=True, download_name="all_sessions.csv", mimetype="text/csv")

# ---------- Weekly report page (user) ----------
@app.route("/weekly")
def weekly():
    if "user_id" not in session:
        return redirect(url_for("login"))

    # prepare daily totals for last 7 days, and top subjects
    conn = get_db()
    c = conn.cursor()
    seven_days_ago = (datetime.date.today() - datetime.timedelta(days=6)).isoformat()
    c.execute("""SELECT date, SUM( (substr(duration,1,2) * 3600) + (substr(duration,4,2) * 60) + substr(duration,7,2) ) as secs
                 FROM sessions
                 WHERE user_id=? AND date >= ?
                 GROUP BY date
                 ORDER BY date""", (session["user_id"], seven_days_ago))
    per_day_rows = c.fetchall()

    c.execute("""SELECT subject, SUM( (substr(duration,1,2) * 3600) + (substr(duration,4,2) * 60) + substr(duration,7,2) ) as secs
                 FROM sessions
                 WHERE user_id=? AND date >= ?
                 GROUP BY subject
                 ORDER BY secs DESC""", (session["user_id"], seven_days_ago))
    per_subject_rows = c.fetchall()
    conn.close()

    # Format into lists for charting
    dates = []
    totals = []
    # ensure days with 0 appear
    for i in range(7):
        d = (datetime.date.today() - datetime.timedelta(days=6-i)).isoformat()
        dates.append(d)
        totals.append(0)
    date_to_idx = {dates[i]: i for i in range(len(dates))}
    for row in per_day_rows:
        d = row["date"]
        if d in date_to_idx:
            totals[date_to_idx[d]] = int(row["secs"])

    subjects = [r["subject"] for r in per_subject_rows]
    subject_values = [int(r["secs"]) for r in per_subject_rows]

    return render_template("weekly.html",dates=dates,totals=totals,subjects=subjects,subject_values=subject_values,subject_pairs=list(zip(subjects, subject_values))) # <-- ADD THIS)


# ---------- PDF export (weekly user) ----------
@app.route("/export_pdf")
def export_pdf():
    if "user_id" not in session:
        return redirect(url_for("login"))

    seven_days_ago = (datetime.date.today() - datetime.timedelta(days=6)).isoformat()
    conn = get_db()
    c = conn.cursor()
    c.execute("""SELECT subject, duration, topics, date
                 FROM sessions
                 WHERE user_id=? AND date >= ?
                 ORDER BY date""", (session["user_id"], seven_days_ago))
    rows = c.fetchall()
    conn.close()

    buffer = io.BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)
    p.setFont("Helvetica-Bold", 14)
    p.drawString(40, 770, f"EduLog Weekly Report for {session.get('username')}")

    p.setFont("Helvetica", 10)
    y = 740
    for r in rows:
        line = f"{r['date']} | {r['subject']} | {r['duration']} | {r['topics'] or '-'}"
        p.drawString(40, y, line)
        y -= 14
        if y < 40:
            p.showPage()
            y = 760

    p.showPage()
    p.save()
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name="weekly_report.pdf", mimetype="application/pdf")

# ---------- Run ----------
if __name__ == "__main__":
    app.run(debug=True)