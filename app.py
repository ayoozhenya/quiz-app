
import json
import os
import random
import string
import time
from functools import wraps

import pymysql
from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from flask_socketio import SocketIO, emit, join_room
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")
socketio = SocketIO(app, async_mode="threading")

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": os.environ.get("DB_NAME", "quiz_app"),
    "charset": "utf8mb4",
    "cursorclass": pymysql.cursors.DictCursor,
    "autocommit": False,
}

live_rooms = {}


def get_db():
    return pymysql.connect(**DB_CONFIG)


def db_fetchone(query, params=None):
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            return cur.fetchone()
    finally:
        conn.close()


def db_fetchall(query, params=None):
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            return cur.fetchall()
    finally:
        conn.close()


def db_execute(query, params=None):
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
        conn.commit()
    finally:
        conn.close()


def db_execute_return_id(query, params=None):
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            new_id = cur.lastrowid
        conn.commit()
        return new_id
    finally:
        conn.close()


def current_user():
    return {
        "id": session.get("user_id"),
        "username": session.get("username"),
        "email": session.get("email"),
        "role": session.get("role"),
    } if session.get("user_id") else None


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def organizer_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        if session.get("role") != "organizer":
            flash("Только организатор может выполнять это действие.", "error")
            return redirect(url_for("dashboard"))
        return fn(*args, **kwargs)
    return wrapper


def generate_code():
    while True:
        code = "".join(random.choices(string.ascii_uppercase, k=4))
        exists = db_fetchone("SELECT id FROM quizzes WHERE room_code=%s", (code,))
        if not exists:
            return code


def normalize_questions_from_payload(payload):
    questions = payload.get("questions", [])
    normalized = []

    if not isinstance(questions, list) or not questions:
        return []

    for index, q in enumerate(questions, start=1):
        q_type = q.get("question_type", "text")
        q_text = str(q.get("question_text", "")).strip()
        image_data = q.get("image_data")
        is_multiple = bool(q.get("is_multiple", False))
        options = q.get("options", [])

        if q_type not in ("text", "image"):
            continue
        if not q_text:
            continue
        if q_type == "image" and not image_data:
            continue
        if not isinstance(options, list) or len(options) < 2:
            continue

        clean_options = []
        correct_count = 0
        for opt in options:
            text = str(opt.get("text", "")).strip()
            is_correct = bool(opt.get("is_correct", False))
            if not text:
                continue
            if is_correct:
                correct_count += 1
            clean_options.append({"text": text, "is_correct": is_correct})

        if len(clean_options) < 2 or correct_count == 0:
            continue

        if not is_multiple and correct_count > 1:
            # For single choice keep only the first correct option
            seen_correct = False
            for opt in clean_options:
                if opt["is_correct"]:
                    if not seen_correct:
                        seen_correct = True
                    else:
                        opt["is_correct"] = False
            correct_count = 1

        normalized.append({
            "position": index,
            "question_type": q_type,
            "question_text": q_text,
            "image_data": image_data if q_type == "image" else None,
            "is_multiple": is_multiple,
            "options": clean_options,
        })

    return normalized


def load_quiz_by_id(quiz_id):
    quiz = db_fetchone("""
        SELECT q.*, u.username AS organizer_name, u.email AS organizer_email
        FROM quizzes q
        JOIN users u ON u.id = q.organizer_id
        WHERE q.id=%s
    """, (quiz_id,))
    if not quiz:
        return None

    questions = db_fetchall("""
        SELECT * FROM questions
        WHERE quiz_id=%s
        ORDER BY position ASC, id ASC
    """, (quiz_id,))

    for question in questions:
        opts = db_fetchall("""
            SELECT * FROM quiz_options
            WHERE question_id=%s
            ORDER BY position ASC, id ASC
        """, (question["id"],))
        question["options"] = opts

    categories = db_fetchall("""
        SELECT c.id, c.name
        FROM categories c
        JOIN quiz_categories qc ON qc.category_id = c.id
        WHERE qc.quiz_id=%s
        ORDER BY c.name ASC
    """, (quiz_id,))

    quiz["questions"] = questions
    quiz["categories"] = categories
    return quiz


def load_quiz_by_room(room_code):
    quiz = db_fetchone("""
        SELECT q.*, u.username AS organizer_name
        FROM quizzes q
        JOIN users u ON u.id = q.organizer_id
        WHERE q.room_code=%s
    """, (room_code,))
    if not quiz:
        return None

    questions = db_fetchall("""
        SELECT * FROM questions
        WHERE quiz_id=%s
        ORDER BY position ASC, id ASC
    """, (quiz["id"],))
    for question in questions:
        opts = db_fetchall("""
            SELECT * FROM quiz_options
            WHERE question_id=%s
            ORDER BY position ASC, id ASC
        """, (question["id"],))
        question["options"] = opts

    quiz["questions"] = questions
    return quiz


def ensure_live_room(room_code):
    room_code = room_code.upper().strip()
    if room_code in live_rooms:
        return live_rooms[room_code]

    quiz = load_quiz_by_room(room_code)
    if not quiz:
        return None

    live_rooms[room_code] = {
        "quiz_id": quiz["id"],
        "room_code": room_code,
        "status": "waiting",
        "run_id": None,
        "current_index": 0,
        "current_question_id": None,
        "question_deadline": 0,
        "answers": {},
        "participants": {},  # user_id -> username
        "last_emitted_question_token": 0,
    }
    return live_rooms[room_code]


def create_run(quiz_id, room_code):
    return db_execute_return_id("""
        INSERT INTO quiz_runs (quiz_id, room_code, started_at)
        VALUES (%s, %s, NOW())
    """, (quiz_id, room_code))


def upsert_run_participant(run_id, user_id, score=0):
    existing = db_fetchone("""
        SELECT id FROM run_participants
        WHERE run_id=%s AND user_id=%s
    """, (run_id, user_id))
    if existing:
        db_execute("""
            UPDATE run_participants
            SET score=%s
            WHERE id=%s
        """, (score, existing["id"]))
    else:
        db_execute("""
            INSERT INTO run_participants (run_id, user_id, score)
            VALUES (%s, %s, %s)
        """, (run_id, user_id, score))


def save_question_answers(run_id, question_id, answers, question):
    conn = get_db()
    try:
        with conn.cursor() as cur:
            for user_id, payload in answers.items():
                selected = payload["selected"]
                selected_json = json.dumps(selected, ensure_ascii=False)
                correct_set = {
                    opt["id"]
                    for opt in question["options"]
                    if int(opt["is_correct"]) == 1
                }
                selected_set = set(selected)
                is_correct = int(selected_set == correct_set)

                cur.execute("""
                    INSERT INTO answers
                    (run_id, question_id, user_id, selected_option_ids, is_correct, answered_at)
                    VALUES (%s, %s, %s, %s, %s, NOW())
                """, (run_id, question_id, user_id, selected_json, is_correct))

                if is_correct:
                    cur.execute("""
                        UPDATE run_participants
                        SET score = score + 1
                        WHERE run_id=%s AND user_id=%s
                    """, (run_id, user_id))
        conn.commit()
    finally:
        conn.close()


def emit_room_state(room_code):
    room = live_rooms.get(room_code.upper())
    if not room:
        return

    quiz = load_quiz_by_room(room_code)
    if not quiz:
        return

    payload = {
        "room_code": room_code,
        "status": room["status"],
        "current_index": room["current_index"],
        "total": len(quiz["questions"]),
        "question": None,
        "time_left": 0,
    }

    if room["status"] == "running" and room["current_index"] < len(quiz["questions"]):
        question = quiz["questions"][room["current_index"]]
        payload["question"] = serialize_question_for_client(question)

    socketio.emit("room_state", payload, room=room_code.upper())


def serialize_question_for_client(question):
    return {
        "id": question["id"],
        "question_type": question["question_type"],
        "question_text": question["question_text"],
        "image_data": question["image_data"],
        "is_multiple": bool(question["is_multiple"]),
        "options": [
            {
                "id": opt["id"],
                "text": opt["option_text"],
            }
            for opt in question["options"]
        ],
    }


@app.context_processor
def inject_user():
    return {"current_user": current_user()}


@app.route("/")
def home():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "participant")

        if not username or not email or not password:
            flash("Заполните все поля.", "error")
            return redirect(url_for("register"))

        if role not in ("participant", "organizer"):
            role = "participant"

        existing = db_fetchone(
            "SELECT id FROM users WHERE username=%s OR email=%s",
            (username, email)
        )
        if existing:
            flash("Пользователь с таким именем или email уже существует.", "error")
            return redirect(url_for("register"))

        password_hash = generate_password_hash(password)
        db_execute("""
            INSERT INTO users (username, email, password_hash, role)
            VALUES (%s, %s, %s, %s)
        """, (username, email, password_hash, role))

        flash("Регистрация успешна. Теперь войдите.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        login_value = request.form.get("login", "").strip().lower()
        password = request.form.get("password", "")

        user = db_fetchone("""
            SELECT * FROM users
            WHERE LOWER(username)=%s OR LOWER(email)=%s
        """, (login_value, login_value))

        if not user or not check_password_hash(user["password_hash"], password):
            flash("Неверный логин или пароль.", "error")
            return redirect(url_for("login"))

        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["email"] = user["email"]
        session["role"] = user["role"]

        flash("Вы вошли в систему.", "success")
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Вы вышли из системы.", "success")
    return redirect(url_for("home"))


@app.route("/dashboard")
@login_required
def dashboard():
    user = current_user()

    created_quizzes = []
    participated = []

    if user["role"] == "organizer":
        created_quizzes = db_fetchall("""
            SELECT q.id, q.title, q.room_code, q.time_per_question, q.status, q.created_at,
                   COUNT(r.id) AS runs_count
            FROM quizzes q
            LEFT JOIN quiz_runs r ON r.quiz_id = q.id
            WHERE q.organizer_id=%s
            GROUP BY q.id
            ORDER BY q.created_at DESC
        """, (user["id"],))

    participated = db_fetchall("""
        SELECT q.title, q.room_code, r.started_at, r.ended_at, rp.score
        FROM run_participants rp
        JOIN quiz_runs r ON r.id = rp.run_id
        JOIN quizzes q ON q.id = r.quiz_id
        WHERE rp.user_id=%s
        ORDER BY r.started_at DESC
        LIMIT 20
    """, (user["id"],))

    recent_runs = []
    if user["role"] == "organizer":
        recent_runs = db_fetchall("""
            SELECT r.id, r.started_at, r.ended_at, r.room_code, q.title
            FROM quiz_runs r
            JOIN quizzes q ON q.id = r.quiz_id
            WHERE q.organizer_id=%s
            ORDER BY r.started_at DESC
            LIMIT 20
        """, (user["id"],))

    categories = db_fetchall("SELECT id, name FROM categories ORDER BY name ASC")

    return render_template(
        "dashboard.html",
        created_quizzes=created_quizzes,
        participated=participated,
        recent_runs=recent_runs,
        categories=categories
    )


@app.route("/quiz/new")
@organizer_required
def quiz_new():
    categories = db_fetchall("SELECT id, name FROM categories ORDER BY name ASC")
    return render_template("quiz_form.html", quiz=None, categories=categories)


@app.route("/quiz/<int:quiz_id>")
@login_required
def quiz_detail(quiz_id):
    quiz = load_quiz_by_id(quiz_id)
    if not quiz:
        flash("Квиз не найден.", "error")
        return redirect(url_for("dashboard"))

    if quiz["organizer_id"] != session.get("user_id") and session.get("role") != "participant":
        # allow participants to view room code only if they are logged in and know the quiz link? keep open for now
        pass

    runs = db_fetchall("""
        SELECT r.id, r.started_at, r.ended_at
        FROM quiz_runs r
        WHERE r.quiz_id=%s
        ORDER BY r.started_at DESC
        LIMIT 20
    """, (quiz_id,))

    return render_template(
        "quiz_detail.html",
        quiz=quiz,
        runs=runs
    )


@app.route("/play/<room_code>")
@login_required
def play(room_code):
    room_code = room_code.upper().strip()
    quiz = load_quiz_by_room(room_code)
    if not quiz:
        flash("Комната не найдена.", "error")
        return redirect(url_for("dashboard"))

    room = ensure_live_room(room_code)
    return render_template(
        "play.html",
        quiz=quiz,
        room=room,
        room_code=room_code
    )


@app.post("/api/quizzes")
@organizer_required
def api_create_quiz():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    description = str(data.get("description", "")).strip()
    time_per_question = int(data.get("time_per_question", 20))
    categories_raw = data.get("categories", [])
    questions = normalize_questions_from_payload(data)

    if not title:
        return jsonify({"error": "Укажите название квиза"}), 400
    if not questions:
        return jsonify({"error": "Добавьте хотя бы один корректный вопрос"}), 400
    if time_per_question < 5:
        time_per_question = 5

    if not isinstance(categories_raw, list):
        categories_raw = []

    category_names = []
    for c in categories_raw:
        name = str(c).strip()
        if name and name not in category_names:
            category_names.append(name)

    room_code = generate_code()

    quiz_id = db_execute_return_id("""
        INSERT INTO quizzes (organizer_id, title, description, room_code, time_per_question, status, created_at)
        VALUES (%s, %s, %s, %s, %s, 'draft', NOW())
    """, (session["user_id"], title, description, room_code, time_per_question))

    # categories
    for name in category_names:
        category = db_fetchone("SELECT id FROM categories WHERE name=%s", (name,))
        if not category:
            category_id = db_execute_return_id("INSERT INTO categories (name) VALUES (%s)", (name,))
        else:
            category_id = category["id"]

        db_execute("""
            INSERT INTO quiz_categories (quiz_id, category_id)
            VALUES (%s, %s)
        """, (quiz_id, category_id))

    # questions and options
    for pos, question in enumerate(questions, start=1):
        question_id = db_execute_return_id("""
            INSERT INTO questions (quiz_id, position, question_type, question_text, image_data, is_multiple)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            quiz_id,
            pos,
            question["question_type"],
            question["question_text"],
            question["image_data"],
            1 if question["is_multiple"] else 0
        ))

        for opt_pos, option in enumerate(question["options"], start=1):
            db_execute("""
                INSERT INTO quiz_options (question_id, position, option_text, is_correct)
                VALUES (%s, %s, %s, %s)
            """, (
                question_id,
                opt_pos,
                option["text"],
                1 if option["is_correct"] else 0
            ))

    return jsonify({
        "ok": True,
        "quiz_id": quiz_id,
        "room_code": room_code,
        "redirect": url_for("quiz_detail", quiz_id=quiz_id)
    })


def start_live_quiz(quiz):
    room_code = quiz["room_code"]
    room = ensure_live_room(room_code)
    if not room:
        return jsonify({"error": "Комната не найдена"}), 404

    if room["status"] == "running":
        return jsonify({"error": "Квиз уже запущен"}), 400

    room["status"] = "running"
    room["current_index"] = 0
    room["answers"] = {}
    room["current_question_id"] = None
    room["question_deadline"] = 0

    db_execute("""
        UPDATE quizzes
        SET status='running', started_at=NOW(), ended_at=NULL
        WHERE id=%s
    """, (quiz["id"],))

    run_id = create_run(quiz["id"], room_code)
    room["run_id"] = run_id

    for user_id in room["participants"].keys():
        upsert_run_participant(run_id, user_id, 0)

    socketio.emit("quiz_started", {
        "room_code": room_code,
        "title": quiz["title"]
    }, room=room_code)

    socketio.start_background_task(run_quiz_loop, room_code)
    return jsonify({"ok": True, "room_code": room_code})


@app.post("/api/quizzes/<int:quiz_id>/start")
@organizer_required
def api_start_quiz(quiz_id):
    quiz = load_quiz_by_id(quiz_id)
    if not quiz:
        return jsonify({"error": "Квиз не найден"}), 404
    if quiz["organizer_id"] != session["user_id"]:
        return jsonify({"error": "Нет доступа"}), 403
    return start_live_quiz(quiz)


@app.post("/api/rooms/<room_code>/start")
@organizer_required
def api_start_quiz_by_room(room_code):
    room_code = room_code.upper().strip()
    quiz = load_quiz_by_room(room_code)
    if not quiz:
        return jsonify({"error": "Комната не найдена"}), 404
    if quiz["organizer_id"] != session["user_id"]:
        return jsonify({"error": "Нет доступа"}), 403
    return start_live_quiz(quiz)


def run_quiz_loop(room_code):
    room = live_rooms.get(room_code)
    if not room:
        return

    quiz = load_quiz_by_room(room_code)
    if not quiz:
        return

    questions = quiz["questions"]

    for idx, question in enumerate(questions):
        room = live_rooms.get(room_code)
        if not room or room["status"] != "running":
            return

        room["current_index"] = idx
        room["current_question_id"] = question["id"]
        room["answers"] = {}
        room["question_deadline"] = time.time() + quiz["time_per_question"]
        room["last_emitted_question_token"] += 1
        token = room["last_emitted_question_token"]

        socketio.emit("new_question", {
            "question": serialize_question_for_client(question),
            "time": quiz["time_per_question"],
            "index": idx + 1,
            "total": len(questions),
        }, room=room_code)

        socketio.sleep(quiz["time_per_question"])

        # finalize if still same token and running
        room = live_rooms.get(room_code)
        if not room or room["status"] != "running" or room["last_emitted_question_token"] != token:
            return

        save_question_answers(
            room["run_id"],
            question["id"],
            room["answers"],
            question
        )

        # refresh scores to broadcast
        scores = db_fetchall("""
            SELECT u.username, rp.score
            FROM run_participants rp
            JOIN users u ON u.id = rp.user_id
            WHERE rp.run_id=%s
            ORDER BY rp.score DESC, u.username ASC
        """, (room["run_id"],))
        scores_map = {row["username"]: row["score"] for row in scores}

        socketio.emit("scores", scores_map, room=room_code)

    # finish
    room = live_rooms.get(room_code)
    if not room:
        return

    room["status"] = "finished"
    db_execute("""
        UPDATE quiz_runs
        SET ended_at=NOW()
        WHERE id=%s
    """, (room["run_id"],))
    db_execute("""
        UPDATE quizzes
        SET status='finished', ended_at=NOW()
        WHERE room_code=%s
    """, (room_code,))

    scores = db_fetchall("""
        SELECT u.username, rp.score
        FROM run_participants rp
        JOIN users u ON u.id = rp.user_id
        WHERE rp.run_id=%s
        ORDER BY rp.score DESC, u.username ASC
    """, (room["run_id"],))
    scores_map = {row["username"]: row["score"] for row in scores}
    winner = next(iter(scores_map.keys()), "—") if scores_map else "—"

    socketio.emit("quiz_end", {
        "scores": scores_map,
        "winner": winner
    }, room=room_code)


@socketio.on("join_room")
def socket_join_room(data):
    user = current_user()
    if not user:
        emit("error", "Сначала войдите в систему")
        return

    room_code = str(data.get("code", "")).strip().upper()
    room = ensure_live_room(room_code)
    if not room:
        emit("error", "Комната не найдена")
        return

    join_room(room_code)

    room["participants"][user["id"]] = user["username"]

    if room["run_id"]:
        upsert_run_participant(room["run_id"], user["id"], 0)

    emit("joined", {
        "code": room_code,
        "is_host": False,
        "status": room["status"]
    })

    # sync current state to user
    quiz = load_quiz_by_room(room_code)
    if room["status"] == "running" and quiz and room["current_index"] < len(quiz["questions"]):
        question = quiz["questions"][room["current_index"]]
        emit("room_state", {
            "room_code": room_code,
            "status": room["status"],
            "current_index": room["current_index"],
            "total": len(quiz["questions"]),
            "question": serialize_question_for_client(question),
            "time_left": max(0, int(room["question_deadline"] - time.time())),
        })
    else:
        emit("room_state", {
            "room_code": room_code,
            "status": room["status"],
            "current_index": room["current_index"],
            "total": len(quiz["questions"]) if quiz else 0,
            "question": None,
            "time_left": 0,
        })

    emit_room_state(room_code)


@socketio.on("answer")
def socket_answer(data):
    user = current_user()
    if not user:
        return

    room_code = str(data.get("code", "")).strip().upper()
    selected = data.get("selected", [])
    if not isinstance(selected, list):
        selected = [selected]

    room = live_rooms.get(room_code)
    if not room or room["status"] != "running":
        return

    if user["id"] not in room["participants"]:
        return

    if user["id"] in room["answers"]:
        return

    if time.time() > room["question_deadline"]:
        return

    quiz = load_quiz_by_room(room_code)
    if not quiz or room["current_index"] >= len(quiz["questions"]):
        return

    question = quiz["questions"][room["current_index"]]
    option_ids = {str(opt["id"]) for opt in question["options"]}

    cleaned_selected = []
    for item in selected:
        item = str(item)
        if item in option_ids:
            cleaned_selected.append(int(item))

    if not cleaned_selected:
        return

    if not question["is_multiple"] and len(cleaned_selected) > 1:
        cleaned_selected = cleaned_selected[:1]

    room["answers"][user["id"]] = {
        "selected": cleaned_selected
    }


@socketio.on("request_state")
def socket_request_state(data):
    room_code = str(data.get("code", "")).strip().upper()
    room = live_rooms.get(room_code)
    if not room:
        emit("error", "Комната не найдена")
        return

    quiz = load_quiz_by_room(room_code)
    if not quiz:
        emit("error", "Квиз не найден")
        return

    payload = {
        "room_code": room_code,
        "status": room["status"],
        "current_index": room["current_index"],
        "total": len(quiz["questions"]),
        "question": None,
        "time_left": max(0, int(room["question_deadline"] - time.time())) if room["status"] == "running" else 0,
    }

    if room["status"] == "running" and room["current_index"] < len(quiz["questions"]):
        payload["question"] = serialize_question_for_client(quiz["questions"][room["current_index"]])

    emit("room_state", payload)


@app.route("/api/my-history")
@login_required
def api_my_history():
    rows = db_fetchall("""
        SELECT q.title, q.room_code, r.started_at, r.ended_at, rp.score
        FROM run_participants rp
        JOIN quiz_runs r ON r.id = rp.run_id
        JOIN quizzes q ON q.id = r.quiz_id
        WHERE rp.user_id=%s
        ORDER BY r.started_at DESC
    """, (session["user_id"],))
    return jsonify(rows)


if __name__ == "__main__":
    socketio.run(app, host="127.0.0.1", port=5050, debug=True, allow_unsafe_werkzeug=True)
