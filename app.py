# app.py
from flask import Flask, request, jsonify, render_template, session as flask_session
from flask_cors import CORS
# ...
app = Flask(...)
CORS(app)   # add this after app creation

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from flask_jwt_extended import (
    JWTManager, create_access_token, jwt_required, get_jwt_identity, decode_token
)
from flask_socketio import SocketIO, join_room, leave_room, emit
from datetime import datetime, timedelta
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key')
app.config['JWT_SECRET_KEY'] = os.environ.get('JWT_SECRET_KEY', 'jwt-secret-key')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'app.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
jwt = JWTManager(app)
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="eventlet")

# ------------------
# Models
# ------------------
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)

    def to_dict(self):
        return {"id": self.id, "username": self.username}

class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    due_date = db.Column(db.String(50), nullable=True)  # keep as string for simplicity
    priority = db.Column(db.String(20), default="medium")  # low, medium, high
    status = db.Column(db.String(20), default="todo")  # todo, inprogress, done
    assigned_to = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "created_at": self.created_at.isoformat(),
            "due_date": self.due_date,
            "priority": self.priority,
            "status": self.status,
            "assigned_to": self.assigned_to
        }

class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    room = db.Column(db.String(100), nullable=False)
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "room": self.room,
            "sender_id": self.sender_id,
            "content": self.content,
            "timestamp": self.timestamp.isoformat()
        }

# ------------------
# Routes (Auth + API)
# ------------------
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/register', methods=['POST'])
def register():
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    password = data.get('password', '').strip()
    if not username or not password:
        return jsonify({"msg": "username and password required"}), 400
    if User.query.filter_by(username=username).first():
        return jsonify({"msg": "username already exists"}), 400
    u = User(username=username, password_hash=generate_password_hash(password))
    db.session.add(u)
    db.session.commit()
    return jsonify({"msg": "user created", "user": u.to_dict()}), 201

@app.route('/api/login', methods=['POST'])
def login():
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    password = data.get('password', '').strip()
    if not username or not password:
        return jsonify({"msg":"username and password required"}), 400
    u = User.query.filter_by(username=username).first()
    if not u or not check_password_hash(u.password_hash, password):
        return jsonify({"msg": "invalid credentials"}), 401
    access_token = create_access_token(identity=username, expires_delta=timedelta(days=1))
    return jsonify({"access_token": access_token, "user": u.to_dict()}), 200

# Tasks endpoints
@app.route('/api/tasks', methods=['GET'])
@jwt_required()
def list_tasks():
    tasks = Task.query.order_by(Task.created_at.desc()).all()
    return jsonify([t.to_dict() for t in tasks]), 200

@app.route('/api/tasks', methods=['POST'])
@jwt_required()
def create_task():
    current = get_jwt_identity()
    data = request.get_json() or {}
    title = data.get('title','').strip()
    if not title:
        return jsonify({"msg":"title required"}), 400
    t = Task(
        title=title,
        description=data.get('description',''),
        due_date=data.get('due_date'),
        priority=data.get('priority','medium'),
        status=data.get('status','todo'),
        assigned_to=data.get('assigned_to')
    )
    db.session.add(t)
    db.session.commit()
    return jsonify(t.to_dict()), 201

@app.route('/api/tasks/<int:task_id>', methods=['PUT'])
@jwt_required()
def update_task(task_id):
    data = request.get_json() or {}
    t = Task.query.get(task_id)
    if not t:
        return jsonify({"msg":"task not found"}), 404
    # update allowed fields
    for field in ('title','description','due_date','priority','status','assigned_to'):
        if field in data:
            setattr(t, field, data.get(field))
    db.session.commit()
    return jsonify(t.to_dict()), 200

@app.route('/api/tasks/<int:task_id>', methods=['DELETE'])
@jwt_required()
def delete_task(task_id):
    t = Task.query.get(task_id)
    if not t:
        return jsonify({"msg":"task not found"}), 404
    db.session.delete(t)
    db.session.commit()
    return jsonify({"msg":"deleted"}), 200

# Messages (history)
@app.route('/api/messages/<room>', methods=['GET'])
@jwt_required()
def get_messages(room):
    msgs = Message.query.filter_by(room=room).order_by(Message.timestamp.asc()).limit(200).all()
    out = []
    for m in msgs:
        user = User.query.get(m.sender_id)
        out.append({
            "id": m.id,
            "room": m.room,
            "sender": user.username if user else str(m.sender_id),
            "content": m.content,
            "timestamp": m.timestamp.isoformat()
        })
    return jsonify(out), 200

# ------------------
# Socket.IO events (Realtime chat)
# ------------------
@socketio.on('connect')
def socket_connect(auth):
    """
    Expect client to pass an auth object: {token: "<JWT_TOKEN>"}
    If token invalid or missing, reject connection (return False).
    """
    token = None
    if isinstance(auth, dict):
        token = auth.get('token')
    if not token:
        print("Socket connection rejected: no token provided")
        return False
    try:
        decoded = decode_token(token)
        username = decoded.get('sub')  # we set identity=username
        user = User.query.filter_by(username=username).first()
        if not user:
            print("Socket auth failed: user not found")
            return False
        # store user info in flask session (Socket.IO session)
        flask_session['user_id'] = user.id
        flask_session['username'] = user.username
        print(f"Socket: {user.username} connected")
    except Exception as e:
        print("Socket auth error:", e)
        return False

@socketio.on('join')
def on_join(data):
    room = data.get('room')
    if not room:
        return
    join_room(room)
    emit('status', {'msg': f"{flask_session.get('username')} joined {room}"}, room=room)

@socketio.on('leave')
def on_leave(data):
    room = data.get('room')
    if not room:
        return
    leave_room(room)
    emit('status', {'msg': f"{flask_session.get('username')} left {room}"}, room=room)

@socketio.on('send_message')
def handle_send_message(data):
    """
    data: {room: "roomname", content: "hi"}
    """
    room = data.get('room')
    content = data.get('content','').strip()
    if not room or not content:
        return
    user_id = flask_session.get('user_id')
    if not user_id:
        return
    m = Message(room=room, sender_id=user_id, content=content)
    db.session.add(m)
    db.session.commit()
    user = User.query.get(user_id)
    payload = {
        "room": room,
        "content": content,
        "sender": user.username if user else str(user_id),
        "timestamp": m.timestamp.isoformat()
    }
    emit('message', payload, room=room)

# ------------------
# Startup
# ------------------
if __name__ == '__main__':
    # auto-create DB tables
    with app.app_context():
        db.create_all()
    print("Starting app on http://localhost:5000")
    socketio.run(app, host='0.0.0.0', port=5000, debug=True)
