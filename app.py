import os, json, requests
from flask import Flask, request, jsonify, session
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or os.urandom(32),
    SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", "sqlite:///local.db"),
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE="RENDER" in os.environ,
)
db = SQLAlchemy(app)
FIELDS = ["name", "email", "phone", "address", "class_name"]

class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(150), unique=True)
    phone = db.Column(db.String(20))
    address = db.Column(db.String(300))
    class_name = db.Column(db.String(20))
    password = db.Column(db.String(300))

class Quiz(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"))
    subject = db.Column(db.String(20))
    questions = db.Column(db.Text)
    score = db.Column(db.Integer)

with app.app_context():
    db.create_all()

def body():
    return request.get_json(silent=True) or {}

def fail(msg, code=400):
    return jsonify(error=msg), code

def current():
    return db.session.get(Student, session["sid"]) if "sid" in session else None

def profile(s):
    history = Quiz.query.filter(Quiz.student_id == s.id, Quiz.score.isnot(None)) \
        .order_by(Quiz.id.desc()).limit(5)
    return jsonify(name=s.name, history=[{"subject": q.subject, "score": q.score} for q in history])

@app.get("/")
def home():
    return app.send_static_file("index.html")

@app.post("/api/signup")
def signup():
    d = body()
    data = {f: str(d.get(f, "")).strip() for f in FIELDS}
    data["email"] = data["email"].lower()
    pw = str(d.get("password", ""))
    if not all(data.values()) or "@" not in data["email"] or len(pw) < 8:
        return fail("Saari details bharo. Password kam se kam 8 characters.")
    if Student.query.filter_by(email=data["email"]).first():
        return fail("Ye email pehle se registered hai.")
    s = Student(**data, password=generate_password_hash(pw))
    db.session.add(s)
    db.session.commit()
    session["sid"] = s.id
    return profile(s)

@app.post("/api/login")
def login():
    d = body()
    s = Student.query.filter_by(email=str(d.get("email", "")).strip().lower()).first()
    if not s or not check_password_hash(s.password, str(d.get("password", ""))):
        return fail("Email ya password galat hai.", 401)
    session["sid"] = s.id
    return profile(s)

@app.get("/api/me")
def me():
    s = current()
    return profile(s) if s else fail("Login karo.", 401)

@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)

def valid(q):
    return (isinstance(q, dict) and q.get("question") and isinstance(q.get("options"), list)
            and len(q["options"]) == 4 and q.get("answer") in (0, 1, 2, 3))

@app.post("/api/quiz")
def new_quiz():
    s = current()
    if not s:
        return fail("Login karo.", 401)
    subject = body().get("subject")
    if subject not in ["Physics", "Chemistry", "Biology", "Maths", "Mixed"]:
        return fail("Subject chuno.")
    topic = "a mix of Physics, Chemistry, Biology and Maths" if subject == "Mixed" else subject
    prompt = (f"Create 10 new multiple choice questions on {topic} for a class {s.class_name} "
              "student in India. Vary topics. Verify every answer. Return only a JSON array; each item: "
              '{"question": str, "options": [4 strings], "answer": index 0-3, "explanation": str}')
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json"}},
            timeout=60)
        r.raise_for_status()
        qs = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
        assert len(qs) >= 10 and all(valid(q) for q in qs[:10])
    except Exception as e:
        app.logger.error("AI error: %s", e)
        return fail("AI se questions nahi aaye. Thodi der baad try karo.", 502)
    qs = qs[:10]
    quiz = Quiz(student_id=s.id, subject=subject, questions=json.dumps(qs))
    db.session.add(quiz)
    db.session.commit()
    # sahi answers browser ko submit se pehle nahi bhejte
    return jsonify(id=quiz.id, questions=[{"question": q["question"], "options": q["options"]} for q in qs])

@app.post("/api/quiz/<int:qid>/submit")
def submit(qid):
    s = current()
    quiz = db.session.get(Quiz, qid)
    if not s or not quiz or quiz.student_id != s.id:
        return fail("Quiz nahi mila.", 404)
    if quiz.score is not None:
        return fail("Ye quiz pehle hi submit ho chuka hai.")
    qs = json.loads(quiz.questions)
    given = body().get("answers")
    if not isinstance(given, list) or len(given) != len(qs):
        return fail("Answers galat format mein hain.")
    quiz.score = sum(a == q["answer"] for a, q in zip(given, qs))
    db.session.commit()
    return jsonify(score=quiz.score, total=len(qs), questions=qs)

if __name__ == "__main__":
    app.run(debug=True)
