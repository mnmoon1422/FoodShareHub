"""FoodShare Hub backend: Flask + SQLite.

Run:   pip install flask
       python app.py            (then open http://127.0.0.1:5000)
Reset: delete foodshare.db and start again (sample data is re-created).
"""
import os, re, sqlite3, time, secrets
from functools import wraps
from flask import Flask, g, jsonify, request, session, send_from_directory, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = os.path.dirname(os.path.abspath(__file__))
# DATA_DIR: where the database and uploads live. Set it to a persistent disk when you deploy.
DATA = os.environ.get("DATA_DIR", BASE)
DB = os.path.join(DATA, "foodshare.db")
UPLOADS = os.path.join(DATA, "uploads")           # delivery photos (logged-in users only)
FOODPICS = os.path.join(DATA, "uploads_food")     # food photos on posts (public)
DOCS = os.path.join(DATA, "uploads_private")      # ID / NGO certificates (admin only)
for d in (DATA, UPLOADS, FOODPICS, DOCS):
    os.makedirs(d, exist_ok=True)
MAX_CODE_TRIES = 5                                # wrong handover codes before a delivery is locked


def load_secret():
    """SECRET_KEY from the environment, otherwise a random key saved once in DATA_DIR (never a hard-coded one)."""
    k = os.environ.get("SECRET_KEY")
    if k:
        return k
    f = os.path.join(DATA, "secret.key")
    if not os.path.exists(f):
        with open(f, "w") as fh:
            fh.write(secrets.token_hex(32))
    return open(f).read().strip()

app = Flask(__name__, static_folder=None)
app.secret_key = load_secret()
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE") == "1"   # set to 1 when served over HTTPS
H = 3600 * 1000
EXT = {".jpg", ".jpeg", ".png"}
DOC_EXT = {".jpg", ".jpeg", ".png", ".pdf"}


# ------------------------------------------------------------------ database
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()


def q(sql, *a):
    return db().execute(sql, a).fetchall()


def q1(sql, *a):
    return db().execute(sql, a).fetchone()


def now():
    return int(time.time() * 1000)


SCHEMA = """
CREATE TABLE users(email TEXT PRIMARY KEY, pass_hash TEXT NOT NULL, name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('donor','volunteer','ngo','admin')),
  status TEXT NOT NULL DEFAULT 'active',            -- active | pending | rejected
  area TEXT, doc TEXT, doc_file TEXT, applied INTEGER DEFAULT 0, applied_at INTEGER);
CREATE TABLE ngos(id TEXT PRIMARY KEY, name TEXT, addr TEXT, phone TEXT, hours TEXT);
CREATE TABLE posts(id TEXT PRIMARY KEY, title TEXT, type TEXT, qty INTEGER, area TEXT, addr TEXT,
  deadline INTEGER, by_name TEXT, donor TEXT, phone TEXT, status TEXT, tone TEXT, claimer TEXT,
  dropoff TEXT, otp TEXT, otp_ok INTEGER DEFAULT 0, photo TEXT, fed INTEGER,
  picked_at INTEGER, delivered_at INTEGER, seed INTEGER DEFAULT 0, notes TEXT,
  otp_tries INTEGER DEFAULT 0, locked INTEGER DEFAULT 0, food_photo TEXT);
CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, post_id TEXT, t INTEGER, ev TEXT);
CREATE TABLE meals(id TEXT PRIMARY KEY, date TEXT, people INTEGER, area TEXT, food TEXT, occasion TEXT,
  donor TEXT, status TEXT DEFAULT 'open');
CREATE TABLE donations(id TEXT PRIMARY KEY, name TEXT, amount INTEGER, method TEXT,
  txid TEXT UNIQUE, t INTEGER, status TEXT DEFAULT 'pending', by_email TEXT);
CREATE TABLE notifications(id INTEGER PRIMARY KEY AUTOINCREMENT, user_email TEXT, t INTEGER,
  msg TEXT, is_read INTEGER DEFAULT 0);
"""


def seed(con):
    n = now()
    unusable = lambda: generate_password_hash(secrets.token_hex(16))
    demo = generate_password_hash("demo1234")
    users = [
        ("nusrat@example.com", demo, "Nusrat Jahan", "donor", "active", None, None, 0, None),
        ("rakib@example.com", demo, "Rakib Hasan", "volunteer", "active", None, None, 0, None),
        ("hope@foodbank.org", demo, "Hope Food Bank", "ngo", "active", None, None, 0, None),
        ("admin@foodsharehub.org", demo, "Admin", "admin", "active", None, None, 0, None),
        ("info@shishuahar.org", demo, "Shishu Ahar Foundation", "ngo", "pending", "Mohammadpur", "NGO certificate.pdf", 1, n - 24 * H),
        ("nadia@example.com", demo, "Nadia Islam", "volunteer", "pending", "Dhanmondi", "Photo ID.jpg", 1, n - 3 * H),
        ("tanvir@example.com", demo, "Tanvir Ahmed", "volunteer", "pending", "Uttara", "Photo ID.jpg", 1, n - 1 * H),
        # sample people behind the seeded posts (no usable password)
        ("sabbir@example.com", unusable(), "Sabbir Ahmed", "volunteer", "active", None, None, 0, None),
        ("tanim@example.com", unusable(), "Tanim Chowdhury", "volunteer", "active", None, None, 0, None),
        ("kitchen@mirpur.org", unusable(), "Mirpur Street Kitchen", "ngo", "active", None, None, 0, None),
        ("royal@example.com", unusable(), "Royal Convention Hall", "donor", "active", None, None, 0, None),
        ("kacchi@example.com", unusable(), "Kacchi Corner", "donor", "active", None, None, 0, None),
        ("greenview@example.com", unusable(), "Green View Hostel", "donor", "active", None, None, 0, None),
        ("sunrise@example.com", unusable(), "Sunrise Canteen", "donor", "active", None, None, 0, None),
    ]
    con.executemany("INSERT INTO users(email,pass_hash,name,role,status,area,doc,applied,applied_at) VALUES(?,?,?,?,?,?,?,?,?)", users)
    con.executemany("INSERT INTO ngos VALUES(?,?,?,?,?)", [
        ("hope@foodbank.org", "Hope Food Bank", "Kamalapur Railway Station Road, Kamalapur", "01700-112233", "Daily 9 am – 11 pm"),
        ("kitchen@mirpur.org", "Mirpur Street Kitchen", "Section 11 Community Centre, Mirpur", "01322-556677", "Daily 10 am – 10 pm"),
    ])
    P = "INSERT INTO posts(id,title,type,qty,area,addr,deadline,by_name,donor,phone,status,tone,claimer,dropoff,otp,otp_ok,photo,fed,picked_at,delivered_at,seed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    con.executemany(P, [
        ("FD-1024", "Wedding biryani & chicken roast", "Cooked meal", 60, "Mirpur 10", "Royal Convention Hall, Mirpur 10", n + int(2.2 * H), "Royal Convention Hall", "royal@example.com", "01712-345678", "open", "", None, None, None, 0, None, None, None, None, 0),
        ("FD-1025", "Restaurant rice, dal & curry", "Cooked meal", 25, "Mirpur 2", "Kacchi Corner, Mirpur 2", n + int(3.7 * H), "Kacchi Corner", "kacchi@example.com", "01811-222333", "open", "amber", None, None, None, 0, None, None, None, None, 0),
        ("FD-1026", "Hostel dinner (rice & egg curry)", "Cooked meal", 40, "Kazipara", "Green View Hostel, Kazipara", n + int(1.1 * H), "Green View Hostel", "greenview@example.com", "01911-444555", "claimed", "", "sabbir@example.com", "hope@foodbank.org", "4821", 0, None, None, None, None, 0),
        ("FD-1019", "Birthday party leftovers", "Cooked meal", 30, "Dhanmondi", "House 7, Road 4, Dhanmondi", n - 20 * H, "Nusrat J.", "nusrat@example.com", "01712-345678", "delivered", "amber", "rakib@example.com", "hope@foodbank.org", "7305", 1, "seed", 28, n - int(22.6 * H), n - int(21.7 * H), 1),
        ("FD-1015", "Canteen lunch packs", "Cooked meal", 20, "Mohammadpur", "Sunrise Canteen, Mohammadpur", n - 30 * H, "Sunrise Canteen", "sunrise@example.com", "01655-909090", "delivered", "", "tanim@example.com", "kitchen@mirpur.org", "1193", 1, "seed", 18, n - int(32.4 * H), n - int(31.8 * H), 1),
    ])
    ev = lambda pid, h, t: (pid, n - int(h * H), t)
    con.executemany("INSERT INTO events(post_id,t,ev) VALUES(?,?,?)", [
        ev("FD-1024", 0.4, "Posted by Royal Convention Hall"),
        ev("FD-1025", 0.2, "Posted by Kacchi Corner"),
        ev("FD-1026", 0.9, "Posted by Green View Hostel"),
        ev("FD-1026", 0.6, "Claimed by Sabbir Ahmed · drop-off: Hope Food Bank"),
        ev("FD-1019", 24, "Posted by Nusrat J."),
        ev("FD-1019", 23.2, "Claimed by Rakib Hasan · drop-off: Hope Food Bank"),
        ev("FD-1019", 22.6, "Picked up"),
        ev("FD-1019", 21.7, "Delivered · handover code verified · photo uploaded"),
        ev("FD-1015", 34, "Posted by Sunrise Canteen"),
        ev("FD-1015", 33.1, "Claimed by Tanim Chowdhury · drop-off: Mirpur Street Kitchen"),
        ev("FD-1015", 32.4, "Picked up"),
        ev("FD-1015", 31.8, "Delivered · handover code verified · photo uploaded"),
    ])
    con.execute("INSERT INTO meals VALUES('MP-301','2026-11-06',50,'Kamalapur','Khichuri','','nusrat@example.com','open')")
    con.executemany("INSERT INTO donations VALUES(?,?,?,?,?,?,?,?)", [
        ("DN-1", "Arif Rahman", 500, "Nagad", "71HZ0QA5RT", n - 42 * 60000, "pending", None),
        ("DN-2", "Tania Sultana", 2000, "bKash", "8BD2LM7R1C", n - 1 * H, "pending", None),
        ("DN-3", "Imran Kabir", 1000, "bKash", "6TQ9WE4Z0V", n - 2 * H, "pending", None),
        # sample history so the campaign page is not empty on a fresh install
        ("DN-S1", "Sample donor 1", 500, "bKash", "SAMPLE0001", n - 30 * H, "verified", None),
        ("DN-S2", "Sample donor 2", 1000, "Nagad", "SAMPLE0002", n - 29 * H, "verified", None),
        ("DN-S3", "Sample donor 3", 2000, "bKash", "SAMPLE0003", n - 28 * H, "verified", None),
        ("DN-S4", "Sample donor 4", 1500, "bKash", "SAMPLE0004", n - 27 * H, "verified", None),
    ])


def init_db():
    fresh = not os.path.exists(DB)
    con = sqlite3.connect(DB)
    if fresh:
        con.executescript(SCHEMA)
        seed(con)
        con.commit()
    else:  # add the columns that older databases do not have yet
        have = {r[1] for r in con.execute("PRAGMA table_info(posts)")}
        for col, ddl in (("otp_tries", "INTEGER DEFAULT 0"), ("locked", "INTEGER DEFAULT 0"), ("food_photo", "TEXT")):
            if col not in have:
                con.execute(f"ALTER TABLE posts ADD COLUMN {col} {ddl}")
        con.commit()
    con.close()


# ------------------------------------------------------------------ helpers
def err(msg, code=400):
    return jsonify(error=msg), code


def me():
    e = session.get("email")
    if not e:
        return None
    u = q1("SELECT * FROM users WHERE email=?", e)
    return u if u and u["status"] == "active" else None


def need(*roles):
    def deco(fn):
        @wraps(fn)
        def inner(*a, **k):
            u = me()
            if not u:
                return err("Please log in first.", 401)
            if roles and u["role"] not in roles:
                return err("Your account is not allowed to do this.", 403)
            return fn(u, *a, **k)
        return inner
    return deco


def notify(email, msg):
    if email:
        db().execute("INSERT INTO notifications(user_email,t,msg) VALUES(?,?,?)", (email, now(), msg))


def log(pid, ev):
    db().execute("INSERT INTO events(post_id,t,ev) VALUES(?,?,?)", (pid, now(), ev))


def rel(ms):
    m = (now() - ms) // 60000
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m} min ago"
    if m < 24 * 60:
        return f"{m // 60} h ago"
    d = m // (24 * 60)
    return f"{d} day{'s' if d > 1 else ''} ago"


def save_file(f, folder, prefix, allowed):
    ext = os.path.splitext(secure_filename(f.filename or ""))[1].lower()
    if ext not in allowed:
        return None
    name = f"{prefix}-{secrets.token_hex(4)}{ext}"
    f.save(os.path.join(folder, name))
    return name


def display_name(email):
    r = q1("SELECT name FROM users WHERE email=?", email) if email else None
    return r["name"] if r else "A volunteer"


# ------------------------------------------------------------------ state
def post_json(p, u):
    uid = u["email"] if u else None
    role = u["role"] if u else "guest"
    is_owner = uid and p["donor"] == uid
    is_claimer = uid and p["claimer"] == uid
    is_ngo = uid and p["dropoff"] == uid
    privileged = role == "admin" or is_owner or is_claimer or is_ngo
    out = dict(
        id=p["id"], title=p["title"], type=p["type"], qty=p["qty"], area=p["area"], deadline=p["deadline"],
        by=p["by_name"], donor=p["donor"] if privileged else "", status=p["status"], tone=p["tone"] or "",
        claimer=p["claimer"] or "", vname=display_name(p["claimer"]) if p["claimer"] else "",
        dropoff=p["dropoff"] or "", otpOk=bool(p["otp_ok"]), photo=bool(p["photo"]),
        photoUrl=("/uploads/" + p["photo"]) if p["photo"] and p["photo"] != "seed" and uid else "",
        fed=p["fed"], pickedAt=p["picked_at"], deliveredAt=p["delivered_at"], seed=bool(p["seed"]),
        foodUrl=("/food/" + p["food_photo"]) if p["food_photo"] else "",
        locked=bool(p["locked"]), otpTries=(p["otp_tries"] or 0) if privileged else 0,
        notes=(p["notes"] or "") if privileged else "",
        addr=p["addr"] if privileged else "", phone=p["phone"] if privileged else "",
        otp=p["otp"] if (is_ngo and p["status"] in ("claimed", "picked")) else "",
        log=[{"t": e["t"], "ev": e["ev"]} for e in q("SELECT t,ev FROM events WHERE post_id=? ORDER BY t,id", p["id"])] if privileged else [],
    )
    return out


@app.get("/api/state")
def state():
    u = me()
    db().execute("UPDATE posts SET status='expired' WHERE status='open' AND deadline<?", (now(),))
    db().commit()
    role = u["role"] if u else "guest"
    uid = u["email"] if u else None
    rows_p = [p for p in q("SELECT * FROM posts ORDER BY CASE WHEN rowid>5 THEN 0 ELSE 1 END, CASE WHEN rowid>5 THEN -rowid ELSE rowid END")
              if p["status"] != "cancelled" or role == "admin" or (uid and p["donor"] == uid)]
    posts = [post_json(p, u) for p in rows_p]
    # new posts first, then the sample posts
    verified = q1("SELECT COALESCE(SUM(amount),0) a, COUNT(*) c FROM donations WHERE status='verified'")
    fed = q1("SELECT COALESCE(SUM(fed),0) f, COUNT(*) c FROM posts WHERE status='delivered'")
    latest = q1("SELECT p.fed, p.area, p.delivered_at, n.name ngo FROM posts p JOIN ngos n ON n.id=p.dropoff WHERE p.status='delivered' ORDER BY p.delivered_at DESC LIMIT 1")
    st = dict(
        user=dict(email=u["email"], name=u["name"], role=u["role"]) if u else None,
        posts=posts,
        ngos=[dict(id=n["id"], name=n["name"], addr=n["addr"], phone=n["phone"], hours=n["hours"]) for n in q("SELECT * FROM ngos")],
        raised=verified["a"], donors=verified["c"],
        stats=dict(meals=fed["f"], delivered=fed["c"],
                   ngos=q1("SELECT COUNT(*) c FROM ngos")["c"],
                   volunteers=q1("SELECT COUNT(*) c FROM users WHERE role='volunteer' AND status='active'")["c"],
                   locked=q1("SELECT COUNT(*) c FROM posts WHERE locked=1")["c"],
                   latest=dict(fed=latest["fed"], area=latest["area"], ngo=latest["ngo"], when=rel(latest["delivered_at"])) if latest else None),
        meals=[], donations=[], applicants=[], notifs=[], unread=0,
    )
    if role in ("donor", "ngo", "admin"):
        rows = q("SELECT * FROM meals ORDER BY rowid DESC")
        st["meals"] = [dict(id=m["id"], date=m["date"], people=m["people"], area=m["area"], food=m["food"], donor=m["donor"], status=m["status"]) for m in rows if role != "donor" or m["donor"] == uid]
    if uid:
        sql = "SELECT * FROM donations ORDER BY rowid DESC" if role in ("ngo", "admin") else "SELECT * FROM donations WHERE by_email=? ORDER BY rowid DESC"
        rows = q(sql) if role in ("ngo", "admin") else q(sql, uid)
        st["donations"] = [dict(id=d["id"], name=d["name"], amount=d["amount"], method=d["method"], txid=d["txid"], when=rel(d["t"]), status=d["status"], by=d["by_email"] or "") for d in rows]
        nrows = q("SELECT * FROM notifications WHERE user_email=? ORDER BY id DESC LIMIT 30", uid)
        st["notifs"] = [dict(id=n["id"], t=n["t"], msg=n["msg"], read=bool(n["is_read"])) for n in nrows]
        st["unread"] = q1("SELECT COUNT(*) c FROM notifications WHERE user_email=? AND is_read=0", uid)["c"]
    if role == "admin":
        rows = q("SELECT * FROM users WHERE applied=1 ORDER BY applied_at DESC")
        st["applicants"] = [dict(email=a["email"], name=a["name"], role="NGO" if a["role"] == "ngo" else "Volunteer", area=a["area"] or "", doc=a["doc"] or "", hasDoc=bool(a["doc_file"]), when=rel(a["applied_at"]), status={"active": "approved"}.get(a["status"], a["status"])) for a in rows]
    return jsonify(st)


# ------------------------------------------------------------------ auth
@app.post("/api/signup")
def signup():
    f = request.form
    name, email, pw, role = f.get("name", "").strip(), f.get("email", "").strip().lower(), f.get("password", ""), f.get("role", "donor")
    if role not in ("donor", "volunteer", "ngo"):
        return err("Choose a valid account type.")
    if not name or not email:
        return err("Enter your name and phone or email.")
    if len(pw) < 8:
        return err("Password must be at least 8 characters.")
    if q1("SELECT 1 FROM users WHERE email=?", email):
        return err("An account with this email or phone already exists. Log in instead.", 409)
    doc, docfile = None, None
    if role != "donor":
        up = request.files.get("doc")
        if not up or not up.filename:
            return err(("Upload your registration certificate" if role == "ngo" else "Upload a photo ID") + " so the admin can verify you.")
        docfile = save_file(up, DOCS, "doc", DOC_EXT)
        if not docfile:
            return err("The document must be a .jpg, .png or .pdf file.")
        doc = secure_filename(up.filename)
    active = role == "donor"
    db().execute("INSERT INTO users(email,pass_hash,name,role,status,area,doc,doc_file,applied,applied_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (email, generate_password_hash(pw), name, role, "active" if active else "pending", f.get("area"), doc, docfile, 0 if active else 1, now()))
    for a in q("SELECT email FROM users WHERE role='admin'"):
        if not active:
            notify(a["email"], f"New {role} application from {name}.")
    db().commit()
    if active:
        session["email"] = email
    return jsonify(ok=True, pending=not active)


@app.post("/api/login")
def login():
    j = request.get_json(silent=True) or {}
    u = q1("SELECT * FROM users WHERE email=?", str(j.get("id", "")).strip().lower())
    if not u or not check_password_hash(u["pass_hash"], str(j.get("password", ""))):
        return err("Email/phone or password is incorrect.", 401)
    if u["status"] == "pending":
        return err("Your account is still waiting for admin approval.", 403)
    if u["status"] == "rejected":
        return err("Your application was not approved. Contact support for details.", 403)
    session["email"] = u["email"]
    return jsonify(ok=True, name=u["name"], role=u["role"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


# ------------------------------------------------------------------ food posts
@app.post("/api/posts")
@need("donor")
def create_post(u):
    j = request.form if request.form else (request.get_json(silent=True) or {})
    truthy = lambda v: str(v).lower() in ("true", "1", "on")
    title, addr = str(j.get("title", "")).strip(), str(j.get("addr", "")).strip()
    if not title or not addr:
        return err("Add a food title and pickup address.")
    try:
        dl, qty = int(float(j.get("deadline") or 0)), max(1, int(j.get("qty") or 1))
    except ValueError:
        return err("Check the quantity and the pickup deadline.")
    if dl <= now():
        return err("The pickup deadline must be in the future.")
    if not (truthy(j.get("safe1")) and truthy(j.get("safe2"))):
        return err("Tick both food safety checks before publishing.")
    photo = None
    up = request.files.get("photo")
    if up and up.filename:
        photo = save_file(up, FOODPICS, "food", EXT)
        if not photo:
            return err("The food photo must be a .jpg or .png file.")
    last = q1("SELECT MAX(CAST(SUBSTR(id,4) AS INTEGER)) m FROM posts")["m"] or 1029
    pid = f"FD-{last + 1}"
    db().execute("INSERT INTO posts(id,title,type,qty,area,addr,deadline,by_name,donor,phone,status,tone,notes,food_photo) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, title, j.get("type", "Cooked meal"), qty, j.get("area", ""), addr, dl, u["name"], u["email"], j.get("phone", ""), "open", "amber", j.get("notes", ""), photo))
    log(pid, "Posted by " + u["name"])
    db().commit()
    return jsonify(ok=True, id=pid)


@app.post("/api/posts/<pid>/update")
@need("donor")
def update_post(u, pid):
    j = request.get_json(silent=True) or {}
    title, addr = str(j.get("title", "")).strip(), str(j.get("addr", "")).strip()
    if not title or not addr:
        return err("Add a food title and pickup address.")
    try:
        dl, qty = int(float(j.get("deadline") or 0)), max(1, int(j.get("qty") or 1))
    except ValueError:
        return err("Check the quantity and the pickup deadline.")
    if dl <= now():
        return err("The pickup deadline must be in the future.")
    c = db().execute("UPDATE posts SET title=?,qty=?,addr=?,deadline=?,phone=?,notes=? WHERE id=? AND donor=? AND status='open'",
                     (title, qty, addr, dl, str(j.get("phone", "")), str(j.get("notes", "")), pid, u["email"]))
    if c.rowcount == 0:
        return err("Only your own posts that are still open can be edited (it may have just been claimed).", 409)
    log(pid, "Post edited by the donor")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/posts/<pid>/cancel")
@need("donor")
def cancel_post(u, pid):
    c = db().execute("UPDATE posts SET status='cancelled' WHERE id=? AND donor=? AND status='open'", (pid, u["email"]))
    if c.rowcount == 0:
        return err("Only your own posts that are still open can be cancelled (it may have just been claimed).", 409)
    log(pid, "Cancelled by the donor")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/posts/<pid>/claim")
@need("volunteer", "ngo")
def claim(u, pid):
    p = q1("SELECT * FROM posts WHERE id=?", pid)
    ngo = q1("SELECT * FROM ngos WHERE id=?", (request.get_json(silent=True) or {}).get("dropoff"))
    if not p:
        return err("Post not found.", 404)
    if not ngo:
        return err("Choose an NGO to deliver to.")
    # atomic claim: only succeeds if still open and not expired
    c = db().execute("UPDATE posts SET status='claimed',claimer=?,dropoff=?,otp=? WHERE id=? AND status='open' AND deadline>?",
                     (u["email"], ngo["id"], str(1000 + secrets.randbelow(9000)), pid, now()))
    if c.rowcount == 0:
        return err("Already claimed by someone else, or expired.", 409)
    log(pid, f"Claimed by {u['name']} · drop-off: {ngo['name']}")
    notify(p["donor"], f"{u['name']} claimed your post “{p['title']}” and will deliver it to {ngo['name']}.")
    notify(ngo["id"], f"Incoming delivery: “{p['title']}” ({p['qty']} servings) from {u['name']}. Your handover code is on your dashboard.")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/posts/<pid>/pickup")
@need("volunteer", "ngo")
def pickup(u, pid):
    p = q1("SELECT * FROM posts WHERE id=?", pid)
    if not p or p["claimer"] != u["email"] or p["status"] != "claimed":
        return err("You can only mark your own claimed posts as picked up.", 403)
    db().execute("UPDATE posts SET status='picked',picked_at=? WHERE id=?", (now(), pid))
    log(pid, "Picked up")
    notify(p["donor"], f"Your food “{p['title']}” was picked up by {u['name']} and is on the way.")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/posts/<pid>/deliver")
@need("volunteer", "ngo")
def deliver(u, pid):
    p = q1("SELECT * FROM posts WHERE id=?", pid)
    if not p or p["claimer"] != u["email"] or p["status"] != "picked":
        return err("You can only deliver food you have picked up.", 403)
    ngo = q1("SELECT * FROM ngos WHERE id=?", p["dropoff"])
    if p["locked"]:
        return err("This delivery is locked after too many wrong codes. The admin has been notified.", 423)
    if request.form.get("code", "").strip() != p["otp"]:
        tries = (p["otp_tries"] or 0) + 1
        if tries >= MAX_CODE_TRIES:
            db().execute("UPDATE posts SET otp_tries=?, locked=1 WHERE id=?", (tries, pid))
            log(pid, f"Delivery locked after {tries} wrong handover codes")
            for a in q("SELECT email FROM users WHERE role='admin'"):
                notify(a["email"], f"Delivery {pid} was locked: {u['name']} entered {tries} wrong handover codes. Please contact the volunteer and {ngo['name']}.")
            notify(ngo["id"], f"Delivery {pid} was locked after {tries} wrong codes. Only give the code to the volunteer in person.")
            db().commit()
            return err("Too many wrong codes. This delivery is locked and the admin has been notified.", 423)
        db().execute("UPDATE posts SET otp_tries=? WHERE id=?", (tries, pid))
        log(pid, f"Wrong handover code entered ({tries} of {MAX_CODE_TRIES})")
        db().commit()
        return err(f"Wrong handover code ({MAX_CODE_TRIES - tries} {"try" if MAX_CODE_TRIES - tries == 1 else "tries"} left). Ask the person at {ngo['name']} for the 4-digit code.", 422)
    up = request.files.get("photo")
    if not up or not up.filename:
        return err("Add a delivery photo before marking delivered.")
    fn = save_file(up, UPLOADS, pid, EXT)
    if not fn:
        return err("The photo must be a .jpg or .png file.")
    try:
        fed = int(request.form.get("fed") or p["qty"])
    except ValueError:
        fed = p["qty"]
    t = now()
    db().execute("UPDATE posts SET status='delivered',otp_ok=1,photo=?,fed=?,delivered_at=? WHERE id=?", (fn, max(1, fed), t, pid))
    log(pid, "Delivered · handover code verified · photo uploaded")
    notify(p["donor"], f"Your food “{p['title']}” was delivered to {ngo['name']}. {fed} people fed. Thank you!")
    notify(ngo["id"], f"“{p['title']}” was marked as received from {u['name']}.")
    db().commit()
    return jsonify(ok=True, ngo=ngo["name"])


HIDE_COLS = {"pass_hash", "doc", "doc_file", "otp"}


@app.get("/api/admin/db")
@need("admin")
def admin_db(u):
    """Read-only view of every table, for the admin (password hashes hidden)."""
    out = []
    for t in q("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        name = t["name"]
        cols = [c["name"] for c in q(f'PRAGMA table_info("{name}")') if c["name"] not in HIDE_COLS]
        count = q1(f'SELECT COUNT(*) c FROM "{name}"')["c"]
        rows = []
        if cols:
            sel = ",".join(f'"{c}"' for c in cols)
            rows = [list(r) for r in q(f'SELECT {sel} FROM "{name}" ORDER BY rowid DESC LIMIT 100')]
        out.append(dict(name=name, cols=cols, count=count, rows=rows))
    return jsonify(out)


@app.post("/api/posts/<pid>/unlock")
@need("admin")
def unlock(u, pid):
    p = q1("SELECT * FROM posts WHERE id=? AND locked=1", pid)
    if not p:
        return err("This delivery is not locked.", 404)
    # a new code is issued, because the old one may have been guessed
    db().execute("UPDATE posts SET locked=0, otp_tries=0, otp=? WHERE id=?", (str(1000 + secrets.randbelow(9000)), pid))
    log(pid, "Unlocked by admin · new handover code issued")
    notify(p["dropoff"], f"Delivery {pid} was unlocked by the admin. A new handover code is on your dashboard.")
    notify(p["claimer"], f"The admin unlocked delivery {pid}. Ask the NGO for the new handover code.")
    db().commit()
    return jsonify(ok=True)


@app.get("/food/<path:name>")
def food_photo(name):
    return send_from_directory(FOODPICS, name)


@app.get("/uploads/<path:name>")
def uploads(name):
    if not me():
        abort(401)
    return send_from_directory(UPLOADS, name)


@app.get("/api/docs/<email>")
@need("admin")
def doc(u, email):
    r = q1("SELECT doc_file FROM users WHERE email=?", email)
    if not r or not r["doc_file"]:
        abort(404)
    return send_from_directory(DOCS, r["doc_file"])


# ------------------------------------------------------------------ meals, donations, approvals
@app.post("/api/meals")
@need("donor")
def meal(u):
    j = request.get_json(silent=True) or {}
    n = (q1("SELECT COUNT(*) c FROM meals")["c"] or 0) + 302
    db().execute("INSERT INTO meals(id,date,people,area,food,occasion,donor) VALUES(?,?,?,?,?,?,?)",
                 (f"MP-{n}", j.get("date", ""), max(5, int(j.get("people") or 5)), j.get("area", ""), j.get("food", ""), j.get("occasion", ""), u["email"]))
    for g_ in q("SELECT id FROM ngos"):
        notify(g_["id"], f"New meal plan from {u['name']} for {j.get('people')} people.")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/meals/<mid>/accept")
@need("ngo")
def accept_meal(u, mid):
    m = q1("SELECT * FROM meals WHERE id=?", mid)
    if not m:
        return err("Meal plan not found.", 404)
    db().execute("UPDATE meals SET status='accepted' WHERE id=?", (mid,))
    notify(m["donor"], f"{u['name']} accepted your meal plan {mid}.")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/donations")
@need("donor", "volunteer")
def donate(u):
    j = request.get_json(silent=True) or {}
    tx = str(j.get("txid", "")).strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{8,12}", tx):
        return err("Enter the 8–12 character Transaction ID from your SMS.")
    if j.get("method") not in ("bKash", "Nagad") or int(j.get("amount") or 0) <= 0:
        return err("Choose an amount and a payment method.")
    if q1("SELECT 1 FROM donations WHERE txid=?", tx):
        return err("This Transaction ID has already been used.", 409)
    db().execute("INSERT INTO donations VALUES(?,?,?,?,?,?,?,?)",
                 (f"DN-{now()}", str(j.get("name") or u["name"]).strip() or u["name"], int(j["amount"]), j["method"], tx, now(), "pending", u["email"]))
    notify("hope@foodbank.org", f"New donation of Tk {int(j['amount'])} waiting for verification.")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/donations/<did>/<action>")
@need("ngo")
def donation_review(u, did, action):
    if action not in ("verify", "reject"):
        abort(404)
    d = q1("SELECT * FROM donations WHERE id=?", did)
    if not d or d["status"] != "pending":
        return err("This donation was already reviewed.", 409)
    db().execute("UPDATE donations SET status=? WHERE id=?", ("verified" if action == "verify" else "rejected", did))
    notify(d["by_email"], f"Your donation of Tk {d['amount']} was {'verified. Thank you!' if action == 'verify' else 'rejected: the TxID was not found.'}")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/applicants/<email>/<action>")
@need("admin")
def applicant(u, email, action):
    if action not in ("approve", "reject"):
        abort(404)
    a = q1("SELECT * FROM users WHERE email=? AND applied=1", email)
    if not a:
        return err("Applicant not found.", 404)
    db().execute("UPDATE users SET status=? WHERE email=?", ("active" if action == "approve" else "rejected", email))
    if action == "approve" and a["role"] == "ngo" and not q1("SELECT 1 FROM ngos WHERE id=?", email):
        db().execute("INSERT INTO ngos VALUES(?,?,?,?,?)", (email, a["name"], (a["area"] or "Dhaka") + ", Dhaka", "—", "Daily 9 am – 9 pm"))
    notify(email, "Your application was approved. You can now use your account." if action == "approve" else "Your application was not approved.")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/notifications/read")
@need()
def read_notifs(u):
    db().execute("UPDATE notifications SET is_read=1 WHERE user_email=?", (u["email"],))
    db().commit()
    return jsonify(ok=True)


# ------------------------------------------------------------------ pages
@app.get("/")
def index():
    return send_from_directory(BASE, "index.html")


init_db()
if __name__ == "__main__":
    app.run(debug=True, port=5000)
