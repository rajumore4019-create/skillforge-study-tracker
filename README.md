# SkillForge – Personal Learning & Skill Development Tracker

A local-first Flask MVP for tracking skills, topics, and study tasks. The first version includes account registration/login, password hashing, per-user data isolation, a dashboard, skill/topic/task CRUD basics, CSRF protection, and a responsive dark UI.

## Included in this MVP

- Registration, login, logout, and hashed passwords.
- Protected dashboard and user-owned records.
- Create and delete skills.
- Create and delete topics under a skill.
- Create, complete/reopen, and delete tasks.
- Due dates, priorities, overdue counts, and basic dashboard totals.
- SQLite for local use, environment-based configuration, and a basic smoke test.

## Not included yet

This is deliberately a first milestone, not the full production specification. Subtasks, weighted mastery scoring, learning/video/interview activities, milestones, planner/calendar, email/SMS delivery, chatbot/LLM, advanced filters, password reset, profile management, PostgreSQL/Render deployment, and comprehensive tests still need implementation and verification.

## Windows PowerShell setup

1. Install Python 3.12+ and VS Code. During Python installation, enable **Add Python to PATH**.
2. Extract this folder and open `skillforge-study-tracker` in VS Code.
3. Open VS Code Terminal → New Terminal (PowerShell), then run:

```powershell
py --version
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

4. Open `.env`. Replace `SECRET_KEY` with a long random value. Keep `.env` private and never upload it to GitHub.
5. Start the app:

```powershell
python run.py
```

6. Open <http://127.0.0.1:5000>, create your own account, add a skill, then add topics and tasks.

If PowerShell blocks activation, run this once in the current terminal and activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Run the smoke test

```powershell
pytest -q
```

## Database migrations

The MVP creates its local SQLite tables automatically on startup to make first launch simple. Flask-Migrate is included for the next development stage. Before adopting migrations on an existing database, take a backup and baseline the existing schema; do not blindly run `db init` against a live database. For a fresh migration-managed database, use:

```powershell
flask --app run.py db init
flask --app run.py db migrate -m "describe the change"
flask --app run.py db upgrade
```

Do not run `db init` more than once in the same repository.

## GitHub

Create an empty repository named `skillforge-study-tracker` on GitHub, then from this folder:

```powershell
git init
git add .
git commit -m "Build SkillForge MVP"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/skillforge-study-tracker.git
git push -u origin main
```

Check `git status` before pushing. `.env`, local databases, virtual environments, and uploads are ignored by `.gitignore`.

## Next development phases

1. Add editing forms, subtasks, and richer validations.
2. Add learning activities, interviews, revision, and video practice.
3. Add transparent mastery scoring and analytics.
4. Add milestones and daily/weekly planner.
5. Add email/SMS integrations using environment variables and a durable scheduled worker.
6. Add the rule-based study assistant, search/filtering, and pagination.
7. Expand authorization/security tests, add PostgreSQL, and deploy to Render with a separate scheduled worker.

## Security notes

- Passwords are hashed using Werkzeug.
- Mutating forms use Flask-WTF CSRF protection.
- Personal records are queried through the logged-in user's ownership.
- Set a strong `SECRET_KEY` before using beyond local development.
- Do not commit secrets, credentials, local database files, or private user data.
