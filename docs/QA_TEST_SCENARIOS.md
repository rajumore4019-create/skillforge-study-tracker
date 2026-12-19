# SkillForge QA Test Scenarios & Defect Audit

## Known Root Causes Found & Fixed

| Bug ID | Severity | Root Cause Found | Fix Implemented |
|---|---|---|---|
| `SF-001` | Critical | If Render `DATABASE_URL` is empty/unset, `normalize_database_url("")` silently fell back to ephemeral local SQLite. Accounts created earlier were wiped when the container restarted, causing `"Email or password is incorrect."` 5 minutes later. | Added `"engine": db.engine.dialect.name` in `/health` + prominent red banner warning on Render when `dialect != "postgresql"`; fixed persistent session (`remember=True` + 14d lifetime) and `?next=` redirect on login. |
| `SF-002` | High | `login()` ignored `?next=%2Fskills`, always redirecting to `/dashboard`; forms lacked a Show/Hide password toggle and authenticated password change. | Honored safe relative `next` targets on `POST /login`, added Show/Hide password toggles on auth/settings forms, and added `/settings` password update. |
| `SF-003` | High | AI Learning Mentor was only visible inside a lower section on `/dashboard`, not accessible as a floating chatbot across `/skills`, `/tasks`, `/focus`, `/quizzes`, and `/history`. | Added global floating **AI Mentor** FAB & slide-up drawer across all authenticated pages (`X-Requested-With: fetch` AJAX + form fallback). |
| `SF-004` | High | In `/quizzes`, the topic dropdown listed topics from all skills simultaneously; selecting Skill A + Skill B's topic triggered `400 Bad Request`. | Filtered topic options dynamically by selected `skill_id` and safely resolved owned topic -> parent `skill` server-side. |
| `SF-005` | Medium | Completing a Smart Learning Path topic required 3 clicks (`Edit -> Status -> Save`). | Added 1-click completion toggle (`POST /topics/<id>/toggle`) directly on each topic row. |

---

## Complete QA Test Matrix

### 1. Authentication & Persistence
1. **TC-AUTH-01 (Register Happy Path):** Register on `/register` with valid name, unique email, password >= 8 chars, matching confirmation -> redirects to `/dashboard`, session persisted (`remember=True`).
2. **TC-AUTH-02 (Validation Errors):** Short password (<8 chars), mismatched confirmation, or duplicate email -> rejected with field/flash error; no account created.
3. **TC-AUTH-03 (Login + `?next=` Redirect + Show/Hide Toggle):** Visit `/skills` logged out -> redirects to `/login?next=%2Fskills`; toggle password visibility; submit valid credentials -> redirects directly to `/skills`.
4. **TC-AUTH-04 (Wrong Credentials):** Submit wrong password or unknown email -> displays `"Email or password is incorrect."` without leaking account existence.
5. **TC-AUTH-05 (Logout & Session Clear):** Click `Log out` (`POST /logout`) -> clears session and active quiz; protected URLs redirect back to `/login`.
6. **TC-AUTH-06 (Change Password):** Visit `/settings`, submit wrong current password -> rejected; submit valid current + new matching password -> updated; verify new password logs in cleanly.
7. **TC-AUTH-07 (Render PostgreSQL Persistence):** Check `/health` returns `{"status":"ok","database":"connected","engine":"postgresql"}` on Render (never `sqlite` in production!).

### 2. Skills & Smart Learning Path
8. **TC-SKILL-01 (Create / Edit / Delete Skill):** Add skill -> verify in list & Dashboard; edit name/category/status -> verify persisted; delete skill -> cascades topics and tasks.
9. **TC-PATH-01 (Starter Path Generation):** Click `Generate Path` on a skill -> creates `Beginner -> Intermediate -> Advanced -> Practical Project -> Assessment` topics.
10. **TC-PATH-02 (Prerequisite Locking):** Verify `Intermediate` stage stays locked (`Completed/Total` = `0/N`) until all `Beginner` topics are completed via 1-click toggle or edit; then `Intermediate` unlocks automatically and updates `Next Recommended`.
11. **TC-PATH-03 (Spaced Repetition Revision):** Completed topics older than 3 days or failed in a quiz show `Revision Recommended`; clicking `Revised` updates `last_revised_at` and clears alert.

### 3. Tasks, Session Timers & Focus Mode
12. **TC-TASK-01 (Create / Edit / Filter / Delete Task):** Add task with optional topic, due date, priority; filter `All | Pending | Completed`; edit fields; delete task.
13. **TC-TASK-02 (Untimed Completion):** Complete a task without clicking `Start Learning` -> records UTC completion date & time, sets duration to `Unavailable` (never invented).
14. **TC-TASK-03 (Pause / Resume / Finish Session):** Click `Start Learning` -> active for T1 -> `Pause` -> wait T2 -> `Resume` -> active for T3 -> `Finish` -> records `T1 + T3` only (excluding paused gap T2).
15. **TC-TASK-04 (Reopen Preserves History):** Uncheck/reopen completed task -> task becomes `Pending`, `TaskCompletionLog` row stays intact and flagged `Reopened Later`.
16. **TC-FOCUS-01 (Focus Mode):** Open `/focus/<id>` -> distraction-free clock, `Start` / `Pause` / `Resume` / `Finish & Complete` controls work end-to-end.

### 4. AI Personal Learning Mentor & Knowledge Test
17. **TC-CHAT-01 (Global Floating Chatbot):** Open floating **AI Mentor** drawer from any authenticated page (`/skills`, `/tasks`, `/quizzes`, `/history`) -> ask `"What did I learn yesterday?"`, `"What is my next topic?"`, `"What are my weak areas?"`, `"Create my learning plan for this week"` -> verifies database-grounded reply.
18. **TC-CHAT-02 (Create Task & Confirmed Update):** Say `"Create task Practice Joins"` -> creates task; say `"Mark task ... completed"` -> shows `Confirm Update` button -> task only updates after confirmation click.
19. **TC-CHAT-03 (AI Failure Handling):** When `OPENAI_API_KEY` is missing or invalid/offline -> never exposes secrets, shows clear status, and falls back gracefully to DB mentor.
20. **TC-QUIZ-01 (Knowledge Test & Weak Revision Flag):** Generate quiz on `/quizzes` (including topic-skill sync without `400`), submit answers -> shows score, explanations, and flags `<70%` topics for Smart Revision.

### 5. Learning History, Goals, Achievements & Security
21. **TC-HIST-01 (History Filters & Weekly Report):** Filter `/history` by `skill_id`, `status` (`all | completed | reopened`), and `date_from`/`date_to`; verify 7-day report metrics match DB logs.
22. **TC-GOAL-01 (Goals, Streak & Achievements):** Update daily goals -> reflected on Dashboard & `/settings`; verify `STREAK_7` / `FIRST_QUIZ` / `FIRST_TOPIC` unlock ONLY from verified records.
23. **TC-SEC-01 (CSRF, Cross-User Isolation & Open Redirect):** Missing CSRF -> `400`; User B accessing/mutating User A's skills, topics, tasks, focus, mentor messages -> `404`; `next=https://evil.example.com` -> ignored.
24. **TC-RESP-01 (Responsive Viewports & Browser Integrity):** Check `1920px`, `1366px`, `768px`, `390px`, and `320px` across `/login`, `/register`, `/dashboard`, `/skills`, `/tasks`, `/focus`, `/quizzes`, `/history`, `/settings`: `0` horizontal overflow, `0` JS/console errors, `0` HTTP `>= 400` asset failures.
