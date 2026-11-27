import os
import re
import sqlite3
import secrets
import uuid
from datetime import datetime, timezone, timedelta
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, session, jsonify, flash, send_from_directory, abort
from flask_socketio import SocketIO, join_room, emit
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

ROOT = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(ROOT, "taha.db")
UPLOAD_DIR = os.path.join(ROOT, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "DEV-ONLY-change-this-before-deploying-" + secrets.token_hex(16))
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "0") == "1"
socketio = SocketIO(app, cors_allowed_origins=None, async_mode="threading")

ALLOWED_EXTENSIONS = {
    "png", "jpg", "jpeg", "gif", "webp", "pdf", "txt", "doc", "docx",
    "xls", "xlsx", "ppt", "pptx", "zip"
}


def now():
    return datetime.now(timezone.utc).isoformat()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_seen TEXT
        );
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            kind TEXT NOT NULL CHECK(kind IN ('direct','group')),
            direct_key TEXT UNIQUE,
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(created_by) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS members (
            conversation_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            joined_at TEXT NOT NULL,
            last_read_message_id INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(conversation_id, user_id),
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            body TEXT NOT NULL DEFAULT '',
            file_name TEXT,
            file_path TEXT,
            file_type TEXT,
            created_at TEXT NOT NULL,
            edited_at TEXT,
            deleted_at TEXT,
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
            FOREIGN KEY(sender_id) REFERENCES users(id)
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
        CREATE INDEX IF NOT EXISTS idx_members_user ON members(user_id, conversation_id);
        """)
        db.commit()


def current_user_id():
    return session.get("user_id")


def require_login(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user_id():
            return jsonify({"error": "برای ادامه وارد حساب شوید."}), 401
        return fn(*args, **kwargs)
    return wrapper


def check_csrf():
    supplied = request.headers.get("X-CSRF-Token", "")
    expected = session.get("csrf_token", "")
    return bool(supplied and expected and secrets.compare_digest(supplied, expected))


def is_member(db, conversation_id, user_id):
    return db.execute(
        "SELECT 1 FROM members WHERE conversation_id=? AND user_id=?",
        (conversation_id, user_id)
    ).fetchone() is not None


def conversation_room(conversation_id):
    return f"conversation_{conversation_id}"


def message_json(row, viewer_id):
    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "sender_id": row["sender_id"],
        "sender": row["username"],
        "message": row["body"] if not row["deleted_at"] else "این پیام حذف شده است.",
        "created_at": row["created_at"],
        "edited": bool(row["edited_at"]),
        "deleted": bool(row["deleted_at"]),
        "mine": row["sender_id"] == viewer_id,
        "file_name": row["file_name"],
        "file_url": url_for("download_upload", filename=row["file_path"]) if row["file_path"] else None,
        "file_type": row["file_type"]
    }


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


@app.route("/")
def home():
    if not current_user_id():
        return redirect(url_for("login"))
    return render_template("chat.html", username=session["username"], csrf_token=session["csrf_token"])


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
            flash("نام کاربری باید ۳ تا ۲۰ کاراکتر انگلیسی، عدد یا زیرخط باشد.")
            return render_template("auth.html", mode="register")
        if len(password) < 8:
            flash("رمز عبور باید حداقل ۸ کاراکتر باشد.")
            return render_template("auth.html", mode="register")
        try:
            with get_db() as db:
                db.execute(
                    "INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)",
                    (username, generate_password_hash(password), now())
                )
                db.commit()
        except sqlite3.IntegrityError:
            flash("این نام کاربری قبلاً استفاده شده است.")
            return render_template("auth.html", mode="register")
        flash("حساب ساخته شد. حالا وارد شو.")
        return redirect(url_for("login"))
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with get_db() as db:
            user = db.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (username,)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            flash("نام کاربری یا رمز عبور اشتباه است.")
            return render_template("auth.html", mode="login")
        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["csrf_token"] = secrets.token_urlsafe(32)
        return redirect(url_for("home"))
    return render_template("auth.html", mode="login")


@app.post("/logout")
@require_login
def logout():
    supplied = request.form.get("csrf", "")
    expected = session.get("csrf_token", "")
    if not supplied or not expected or not secrets.compare_digest(supplied, expected):
        return "درخواست نامعتبر است.", 400
    session.clear()
    return redirect(url_for("login"))


@app.get("/api/users")
@require_login
def search_users():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify([])
    with get_db() as db:
        rows = db.execute(
            "SELECT id,username FROM users WHERE username LIKE ? COLLATE NOCASE AND id != ? ORDER BY username LIMIT 12",
            (f"%{q}%", current_user_id())
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/api/conversations")
@require_login
def list_conversations():
    uid = current_user_id()
    with get_db() as db:
        rows = db.execute("""
            SELECT c.id,c.title,c.kind,c.created_at,
              (SELECT u.username FROM members m2 JOIN users u ON u.id=m2.user_id
               WHERE m2.conversation_id=c.id AND m2.user_id != ? LIMIT 1) AS other_user,
              (SELECT m.body FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS last_message,
              (SELECT m.created_at FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS last_time,
              (SELECT COUNT(*) FROM messages msg WHERE msg.conversation_id=c.id AND msg.id >
                 COALESCE((SELECT last_read_message_id FROM members WHERE conversation_id=c.id AND user_id=?),0)
                 AND msg.sender_id != ?) AS unread
            FROM conversations c JOIN members mine ON mine.conversation_id=c.id
            WHERE mine.user_id=?
            ORDER BY COALESCE(last_time,c.created_at) DESC
        """, (uid, uid, uid, uid)).fetchall()
    result = []
    for r in rows:
        title = r["title"] or r["other_user"] or "گفت‌وگو"
        result.append({
            "id": r["id"], "title": title, "kind": r["kind"],
            "last_message": r["last_message"] or "هنوز پیامی ارسال نشده",
            "last_time": r["last_time"], "unread": r["unread"]
        })
    return jsonify(result)


@app.post("/api/conversations")
@require_login
def create_conversation():
    if not check_csrf():
        return jsonify({"error": "درخواست نامعتبر است."}), 400
    data = request.get_json(silent=True) or {}
    uid = current_user_id()
    kind = data.get("kind", "direct")
    with get_db() as db:
        if kind == "direct":
            username = str(data.get("username", "")).strip()
            other = db.execute("SELECT id,username FROM users WHERE username=? COLLATE NOCASE", (username,)).fetchone()
            if not other or other["id"] == uid:
                return jsonify({"error": "کاربر موردنظر پیدا نشد."}), 404
            low, high = sorted([uid, other["id"]])
            key = f"{low}:{high}"
            existing = db.execute("SELECT id FROM conversations WHERE direct_key=?", (key,)).fetchone()
            if existing:
                return jsonify({"id": existing["id"]})
            cur = db.execute(
                "INSERT INTO conversations(kind,direct_key,created_by,created_at) VALUES('direct',?,?,?)",
                (key, uid, now())
            )
            cid = cur.lastrowid
            db.executemany(
                "INSERT INTO members(conversation_id,user_id,joined_at) VALUES(?,?,?)",
                [(cid, uid, now()), (cid, other["id"], now())]
            )
        elif kind == "group":
            title = str(data.get("title", "")).strip()
            usernames = data.get("members", [])
            if not title or len(title) > 50 or not isinstance(usernames, list):
                return jsonify({"error": "نام گروه یا اعضا معتبر نیست."}), 400
            ids = {uid}
            for name in usernames[:30]:
                user = db.execute("SELECT id FROM users WHERE username=? COLLATE NOCASE", (str(name).strip(),)).fetchone()
                if user:
                    ids.add(user["id"])
            if len(ids) < 2:
                return jsonify({"error": "برای ساخت گروه حداقل یک عضو دیگر لازم است."}), 400
            cur = db.execute(
                "INSERT INTO conversations(title,kind,created_by,created_at) VALUES(?,'group',?,?)",
                (title, uid, now())
            )
            cid = cur.lastrowid
            db.executemany(
                "INSERT INTO members(conversation_id,user_id,joined_at) VALUES(?,?,?)",
                [(cid, member_id, now()) for member_id in ids]
            )
        else:
            return jsonify({"error": "نوع گفت‌وگو نامعتبر است."}), 400
        db.commit()
    return jsonify({"id": cid}), 201


@app.get("/api/conversations/<int:cid>/messages")
@require_login
def get_messages(cid):
    uid = current_user_id()
    before = request.args.get("before", "")
    with get_db() as db:
        if not is_member(db, cid, uid):
            return jsonify({"error": "دسترسی ندارید."}), 403
        if before.isdigit():
            rows = db.execute("""
                SELECT m.*,u.username FROM messages m JOIN users u ON u.id=m.sender_id
                WHERE m.conversation_id=? AND m.id < ? ORDER BY m.id DESC LIMIT 60
            """, (cid, int(before))).fetchall()[::-1]
        else:
            rows = db.execute("""
                SELECT m.*,u.username FROM messages m JOIN users u ON u.id=m.sender_id
                WHERE m.conversation_id=? ORDER BY m.id DESC LIMIT 60
            """, (cid,)).fetchall()[::-1]
    return jsonify([message_json(r, uid) for r in rows])


def save_message(cid, body, file_info=None):
    uid = current_user_id()
    with get_db() as db:
        if not is_member(db, cid, uid):
            return None, (jsonify({"error": "عضو این گفت‌وگو نیستید."}), 403)
        if not body and not file_info:
            return None, (jsonify({"error": "پیام یا فایل لازم است."}), 400)
        if len(body) > 4000:
            return None, (jsonify({"error": "متن پیام بیش از حد طولانی است."}), 400)
        f_name, f_path, f_type = file_info or (None, None, None)
        cur = db.execute("""
            INSERT INTO messages(conversation_id,sender_id,body,file_name,file_path,file_type,created_at)
            VALUES(?,?,?,?,?,?,?)
        """, (cid, uid, body, f_name, f_path, f_type, now()))
        db.commit()
        mid = cur.lastrowid
        row = db.execute(
            "SELECT m.*,u.username FROM messages m JOIN users u ON u.id=m.sender_id WHERE m.id=?",
            (mid,)
        ).fetchone()
    item = message_json(row, uid)
    socketio.emit("new_message", item, to=conversation_room(cid))
    return item, None


@app.post("/api/conversations/<int:cid>/messages")
@require_login
def post_message(cid):
    if not check_csrf():
        return jsonify({"error": "درخواست نامعتبر است."}), 400
    body = request.form.get("message", "").strip() if request.content_type and "multipart/form-data" in request.content_type else str((request.get_json(silent=True) or {}).get("message", "")).strip()
    file_info = None
    uploaded = request.files.get("file")
    if uploaded and uploaded.filename:
        safe = secure_filename(uploaded.filename)
        ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
        if ext not in ALLOWED_EXTENSIONS:
            return jsonify({"error": "این نوع فایل مجاز نیست."}), 400
        stored = f"{uuid.uuid4().hex}.{ext}"
        uploaded.save(os.path.join(UPLOAD_DIR, stored))
        file_info = (safe[:150], stored, uploaded.mimetype or "application/octet-stream")
    item, error = save_message(cid, body, file_info)
    if error:
        if file_info:
            try: os.remove(os.path.join(UPLOAD_DIR, file_info[1]))
            except OSError: pass
        return error
    return jsonify(item), 201


@app.put("/api/messages/<int:mid>")
@require_login
def edit_message(mid):
    if not check_csrf():
        return jsonify({"error": "درخواست نامعتبر است."}), 400
    body = str((request.get_json(silent=True) or {}).get("message", "")).strip()
    if not body or len(body) > 4000:
        return jsonify({"error": "متن پیام معتبر نیست."}), 400
    with get_db() as db:
        row = db.execute("SELECT * FROM messages WHERE id=? AND sender_id=? AND deleted_at IS NULL", (mid, current_user_id())).fetchone()
        if not row:
            return jsonify({"error": "پیام پیدا نشد یا متعلق به شما نیست."}), 404
        db.execute("UPDATE messages SET body=?,edited_at=? WHERE id=?", (body, now(), mid))
        db.commit()
        cid = row["conversation_id"]
    socketio.emit("message_updated", {"id": mid, "message": body, "edited": True}, to=conversation_room(cid))
    return jsonify({"ok": True})


@app.delete("/api/messages/<int:mid>")
@require_login
def delete_message(mid):
    if not check_csrf():
        return jsonify({"error": "درخواست نامعتبر است."}), 400
    with get_db() as db:
        row = db.execute("SELECT * FROM messages WHERE id=? AND sender_id=?", (mid, current_user_id())).fetchone()
        if not row:
            return jsonify({"error": "پیام پیدا نشد یا متعلق به شما نیست."}), 404
        db.execute("UPDATE messages SET body='',file_name=NULL,file_path=NULL,file_type=NULL,deleted_at=? WHERE id=?", (now(), mid))
        db.commit()
        cid = row["conversation_id"]
    socketio.emit("message_deleted", {"id": mid}, to=conversation_room(cid))
    return jsonify({"ok": True})


@app.post("/api/conversations/<int:cid>/read")
@require_login
def mark_read(cid):
    if not check_csrf():
        return jsonify({"error": "درخواست نامعتبر است."}), 400
    with get_db() as db:
        if not is_member(db, cid, current_user_id()):
            return jsonify({"error": "دسترسی ندارید."}), 403
        last = db.execute("SELECT COALESCE(MAX(id),0) AS n FROM messages WHERE conversation_id=?", (cid,)).fetchone()["n"]
        db.execute("UPDATE members SET last_read_message_id=? WHERE conversation_id=? AND user_id=?", (last, cid, current_user_id()))
        db.commit()
    socketio.emit("read_update", {"conversation_id": cid, "user_id": current_user_id(), "last_read": last}, to=conversation_room(cid))
    return jsonify({"ok": True})


@app.post("/api/heartbeat")
@require_login
def heartbeat():
    with get_db() as db:
        db.execute("UPDATE users SET last_seen=? WHERE id=?", (now(), current_user_id()))
        db.commit()
        active = db.execute("SELECT COUNT(*) AS n FROM users WHERE last_seen >= ?", ((datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat(),)).fetchone()["n"]
    return jsonify({"active_users": active})


@app.get("/uploads/<path:filename>")
@require_login
def download_upload(filename):
    # Files are only served to authenticated users; membership is checked by message ownership.
    with get_db() as db:
        row = db.execute("SELECT conversation_id FROM messages WHERE file_path=? AND deleted_at IS NULL", (filename,)).fetchone()
        if not row or not is_member(db, row["conversation_id"], current_user_id()):
            abort(404)
    return send_from_directory(UPLOAD_DIR, filename, as_attachment=False, download_name=filename)


@socketio.on("join_conversation")
def socket_join(data):
    uid = current_user_id()
    if not uid:
        return
    try:
        cid = int((data or {}).get("conversation_id"))
    except (TypeError, ValueError):
        return
    with get_db() as db:
        if is_member(db, cid, uid):
            join_room(conversation_room(cid))


@socketio.on("typing")
def socket_typing(data):
    uid = current_user_id()
    if not uid:
        return
    try:
        cid = int((data or {}).get("conversation_id"))
    except (TypeError, ValueError):
        return
    with get_db() as db:
        if not is_member(db, cid, uid):
            return
        user = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
    emit("user_typing", {"username": user["username"], "conversation_id": cid}, to=conversation_room(cid), include_self=False)


@app.errorhandler(413)
def too_large(_):
    return jsonify({"error": "حجم فایل بیشتر از ۱۰ مگابایت است."}), 413


if __name__ == "__main__":
    init_db()
    socketio.run(app, host="127.0.0.1", port=5000, debug=True)
