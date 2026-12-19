from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import urllib.error

from app import create_app, db
from app.learning_path import get_skill_learning_path
from app.models import (
    MentorMessage,
    QuizAttempt,
    Skill,
    Task,
    TaskCompletionLog,
    Topic,
    User,
    UserAchievement,
)
from app.services import (
    build_dashboard_metrics,
    complete_or_reopen_task,
    pause_task_session,
    resume_task_session,
    start_task_session,
)


def _setup_app(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SECRET_KEY": "qa-platform-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'platform.db'}",
        }
    )
    with app.app_context():
        db.create_all()
    return app


def _register_and_skill(client, name: str, email: str, skill_name: str = "Python"):
    client.post(
        "/register",
        data={
            "name": name,
            "email": email,
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
        follow_redirects=True,
    )
    client.post(
        "/skills",
        data={"name": skill_name, "category": "Backend", "status": "Learning"},
        follow_redirects=True,
    )


def test_session_timer_excludes_paused_intervals_accurately(tmp_path):
    app = _setup_app(tmp_path)
    client = app.test_client()
    _register_and_skill(client, "Dev", "dev@example.com")

    with app.app_context():
        skill = Skill.query.first()
        task = Task(skill_id=skill.id, title="Build API", priority="High")
        db.session.add(task)
        db.session.commit()
        task_id = task.id

        t0 = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
        start_task_session(task, now=t0)
        # Active for 20 minutes (1200s)
        pause_task_session(task, now=t0 + timedelta(minutes=20))
        assert task.is_paused is True
        assert task.accumulated_seconds == 1200

        # Paused for 45 minutes (MUST NOT be counted!)
        resume_task_session(task, now=t0 + timedelta(minutes=65))
        # Active for 10 more minutes (600s)
        action, log = complete_or_reopen_task(task, now=t0 + timedelta(minutes=75))
        db.session.commit()

        assert action == "completed"
        assert log is not None
        assert log.duration_seconds == 1800  # 20m + 10m = 30m exact active time

    # Also test HTTP pause/resume/focus endpoints
    client.post(
        f"/tasks?skill_id=1",
        data={"skill_id": "1", "topic_id": "0", "title": "Write Docs", "priority": "Medium"},
    )
    with app.app_context():
        t2_id = Task.query.filter_by(title="Write Docs").first().id

    assert client.post(f"/tasks/{t2_id}/start", follow_redirects=True).status_code == 200
    assert client.post(f"/tasks/{t2_id}/pause", follow_redirects=True).status_code == 200
    assert client.post(f"/tasks/{t2_id}/resume", follow_redirects=True).status_code == 200
    focus = client.get(f"/focus/{t2_id}")
    assert focus.status_code == 200
    assert b"Write Docs" in focus.data


def test_smart_learning_path_enforces_prerequisites_and_starter_generation(tmp_path):
    app = _setup_app(tmp_path)
    client = app.test_client()
    _register_and_skill(client, "Sam", "sam@example.com", skill_name="Python")

    with app.app_context():
        skill = Skill.query.first()
        skill_id = skill.id

    res = client.post(f"/skills/{skill_id}/starter-path", follow_redirects=True)
    assert res.status_code == 200
    assert b"Variables &amp; Data Types" in res.data

    with app.app_context():
        skill = db.session.get(Skill, skill_id)
        path = get_skill_learning_path(skill)
        assert path["next_topic"] is not None
        assert path["next_topic"].level == "Beginner"
        assert path["levels"][0]["unlocked"] is True
        assert path["levels"][1]["unlocked"] is False  # Intermediate locked!

        # Complete all Beginner topics -> Intermediate unlocks cleanly!
        for t in skill.topics:
            if t.level == "Beginner":
                t.status = "Completed"
        db.session.commit()

        path_after = get_skill_learning_path(skill)
        assert path_after["levels"][1]["unlocked"] is True
        assert path_after["next_topic"].level == "Intermediate"


def test_ai_mentor_grounded_answers_failure_fallback_and_confirmed_updates(tmp_path, monkeypatch):
    app = _setup_app(tmp_path)
    client = app.test_client()
    _register_and_skill(client, "Nina", "nina@example.com", skill_name="Python")

    with app.app_context():
        user = User.query.filter_by(email="nina@example.com").first()
        skill = Skill.query.filter_by(owner_id=user.id).first()
        yesterday_dt = datetime.now(timezone.utc) - timedelta(days=1)
        t = Task(skill_id=skill.id, title="Master Loops", status="Completed", completed_at=yesterday_dt)
        db.session.add(t)
        db.session.flush()
        db.session.add(
            TaskCompletionLog(
                user_id=user.id,
                skill_id=skill.id,
                task_id=t.id,
                task_title="Master Loops",
                skill_name=skill.name,
                completed_at=yesterday_dt,
                duration_seconds=900,
            )
        )
        t_pending = Task(skill_id=skill.id, title="Practice Dictionaries", status="Pending")
        db.session.add(t_pending)
        db.session.commit()

    # 1. Honest unconfigured DB Mentor Mode + answers real yesterday record
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r_yest = client.post(
        "/mentor/ask", data={"prompt": "What did I learn yesterday?"}, follow_redirects=True
    )
    assert r_yest.status_code == 200
    assert b"Master Loops" in r_yest.data
    assert b"External AI API key not configured" in r_yest.data

    # 2. Task creation via conversation
    r_create = client.post(
        "/mentor/ask", data={"prompt": "Create task Practice SQL Joins"}, follow_redirects=True
    )
    assert r_create.status_code == 200
    with app.app_context():
        assert Task.query.filter_by(title="Practice SQL Joins").first() is not None

    # 3. Task update requires confirmation before changing DB!
    r_upd = client.post(
        "/mentor/ask",
        data={"prompt": "Mark task Practice Dictionaries as completed"},
        follow_redirects=True,
    )
    assert b"Confirm Update" in r_upd.data
    with app.app_context():
        assert Task.query.filter_by(title="Practice Dictionaries").first().status == "Pending"
        msg = MentorMessage.query.filter(MentorMessage.suggested_action_json.isnot(None)).first()
        assert msg is not None
        msg_id = msg.id

    r_confirm = client.post(f"/mentor/confirm/{msg_id}", follow_redirects=True)
    assert r_confirm.status_code == 200
    with app.app_context():
        assert Task.query.filter_by(title="Practice Dictionaries").first().status == "Completed"

    # 4. External AI API failure falls back safely to database mentor
    monkeypatch.setenv("OPENAI_API_KEY", "sk-invalid-test-key")
    with patch("app.mentor.urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
        r_fail = client.post(
            "/mentor/ask", data={"prompt": "How much progress have I made?"}, follow_redirects=True
        )
        assert r_fail.status_code == 200
        assert b"External AI API unavailable" in r_fail.data


def test_quizzes_revision_goals_streak_achievements_and_history_filters(tmp_path):
    app = _setup_app(tmp_path)
    client = app.test_client()
    _register_and_skill(client, "Kabir", "kabir@example.com", skill_name="SQL")

    with app.app_context():
        skill = Skill.query.first()
        topic = Topic(skill_id=skill.id, name="JOINs", level="Intermediate", status="Completed")
        db.session.add(topic)
        db.session.commit()
        skill_id, topic_id = skill.id, topic.id

    # Update daily goals
    g_res = client.post(
        "/goals", data={"daily_goal_minutes": "90", "daily_goal_tasks": "3"}, follow_redirects=True
    )
    assert b"3 tasks &amp; 90 minutes" in g_res.data

    # Generate & fail a quiz -> flags topic for revision!
    client.post(
        "/quizzes",
        data={"action": "generate", "skill_id": str(skill_id), "topic_id": str(topic_id)},
        follow_redirects=True,
    )
    fail_res = client.post(
        "/quizzes",
        data={"action": "submit", "q_0": "wrong", "q_1": "wrong", "q_2": "wrong"},
        follow_redirects=True,
    )
    assert b"flagged for Smart Revision" in fail_res.data

    with app.app_context():
        attempt = QuizAttempt.query.first()
        assert attempt is not None
        assert attempt.needs_revision is True
        # FIRST_QUIZ + FIRST_TOPIC achievements unlocked cleanly
        codes = {a.code for a in UserAchievement.query.all()}
        assert "FIRST_QUIZ" in codes
        assert "FIRST_TOPIC" in codes
        assert "STREAK_7" not in codes  # Never award unverified streak!

        # Seed 7 consecutive days of real completion logs -> unlocks STREAK_7
        user = User.query.first()
        today = datetime.now(timezone.utc)
        for d in range(7):
            db.session.add(
                TaskCompletionLog(
                    user_id=user.id,
                    skill_id=skill_id,
                    task_title=f"Day {d}",
                    skill_name="SQL",
                    completed_at=today - timedelta(days=d),
                    duration_seconds=600,
                )
            )
        db.session.commit()
        m = build_dashboard_metrics(user.id, today=today.date())
        assert m["learning_streak"] == 7
        assert any(a.code == "STREAK_7" for a in m["achievements"])

    # Mark topic revised clears revision flag
    client.post(f"/topics/{topic_id}/revise", follow_redirects=True)
    with app.app_context():
        assert QuizAttempt.query.first().needs_revision is False

    # History filters (skill_id, status, date_from, date_to)
    today_iso = datetime.now(timezone.utc).date().isoformat()
    h = client.get(
        f"/history?skill_id={skill_id}&status=completed&date_from={today_iso}&date_to={today_iso}"
    )
    assert h.status_code == 200
    assert b"Day 0" in h.data


def test_login_next_redirect_settings_topic_toggle_quiz_sync_and_floating_chat(tmp_path):
    app = _setup_app(tmp_path)
    client = app.test_client()
    _register_and_skill(client, "Zara", "zara@example.com", skill_name="Python")

    with app.app_context():
        s1 = Skill.query.filter_by(name="Python").first()
        s2 = Skill(owner_id=s1.owner_id, name="Docker", category="DevOps", status="Learning")
        db.session.add(s2)
        db.session.flush()
        t_s2 = Topic(skill_id=s2.id, name="Containers", level="Beginner", status="Not Started")
        db.session.add(t_s2)
        db.session.commit()
        s1_id, t_s2_id = s1.id, t_s2.id

    # 1. /quizzes must safely handle picking Topic from Skill 2 even if Skill 1 was selected
    q_res = client.post(
        "/quizzes",
        data={"action": "generate", "skill_id": str(s1_id), "topic_id": str(t_s2_id)},
        follow_redirects=True,
    )
    assert q_res.status_code == 200
    assert b"Containers (Docker)" in q_res.data

    # 2. 1-click topic toggle marks Completed and saves last_revised_at
    tog = client.post(f"/topics/{t_s2_id}/toggle", follow_redirects=True)
    assert tog.status_code == 200
    with app.app_context():
        assert db.session.get(Topic, t_s2_id).status == "Completed"

    # 3. Floating chatbot is present across non-dashboard pages & AJAX fetch works
    skills_page = client.get("/skills")
    assert skills_page.status_code == 200
    assert b'id="chatbotDrawer"' in skills_page.data

    ajax_chat = client.post(
        "/mentor/ask",
        headers={"X-Requested-With": "fetch"},
        data={"prompt": "How much progress have I made?"},
    )
    assert ajax_chat.status_code == 200
    assert "reply" in ajax_chat.get_json()

    # 4. Change password in /settings -> log out -> log in via ?next=%2Fskills
    pw_res = client.post(
        "/settings",
        data={
            "action": "password",
            "current_password": "StrongPass123!",
            "new_password": "NewStrongPass999!",
            "confirm_password": "NewStrongPass999!",
        },
        follow_redirects=True,
    )
    assert b"Your password has been updated." in pw_res.data

    client.post("/logout")
    login_next = client.post(
        "/login?next=%2Fskills",
        data={"email": "zara@example.com", "password": "NewStrongPass999!"},
        follow_redirects=False,
    )
    assert login_next.status_code == 302
    assert login_next.headers["Location"].endswith("/skills")

    # 5. /health exposes dialect name without exposing connection strings
    h_json = client.get("/health").get_json()
    assert h_json["status"] == "ok"
    assert h_json["engine"] == "sqlite"
