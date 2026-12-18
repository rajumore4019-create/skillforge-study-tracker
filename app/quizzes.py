from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

from app.models import Skill, Topic

CURATED_BANK: dict[str, list[dict[str, Any]]] = {
    "loop": [
        {
            "prompt": "Which statement immediately exits the innermost loop in Python?",
            "options": ["continue", "break", "pass", "return"],
            "answer": "break",
            "explanation": "'break' stops the current loop immediately, whereas 'continue' skips to the next iteration.",
        },
        {
            "prompt": "What does range(1, 5) produce in a Python for-loop?",
            "options": ["1, 2, 3, 4", "1, 2, 3, 4, 5", "0, 1, 2, 3, 4", "2, 3, 4, 5"],
            "answer": "1, 2, 3, 4",
            "explanation": "range(start, stop) includes the start value and stops before the stop value.",
        },
        {
            "prompt": "When is a 'while' loop generally preferred over a 'for' loop?",
            "options": [
                "When iterating over a fixed list",
                "When repeating until a dynamic condition becomes false",
                "Only when counting backwards",
                "When importing modules",
            ],
            "answer": "When repeating until a dynamic condition becomes false",
            "explanation": "Use 'while' when the iteration count is unknown beforehand and depends on a condition.",
        },
    ],
    "variable": [
        {
            "prompt": "Which Python data type stores True or False values?",
            "options": ["str", "int", "bool", "float"],
            "answer": "bool",
            "explanation": "Boolean values in Python are represented by the 'bool' type (True / False).",
        },
        {
            "prompt": "What is the result of type(42 / 2) in Python 3?",
            "options": ["<class 'int'>", "<class 'float'>", "<class 'str'>", "<class 'bool'>"],
            "answer": "<class 'float'>",
            "explanation": "Single-slash division '/' always returns a floating-point number in Python 3.",
        },
        {
            "prompt": "Which variable name follows standard Python snake_case naming rules?",
            "options": ["2total_hours", "total-hours", "total_hours", "class"],
            "answer": "total_hours",
            "explanation": "Identifiers cannot start with digits, contain hyphens, or use reserved keywords like 'class'.",
        },
    ],
    "function": [
        {
            "prompt": "What does a Python function return if it has no explicit 'return' statement?",
            "options": ["0", "False", "None", "Raises ValueError"],
            "answer": "None",
            "explanation": "Functions without a return value implicitly return None.",
        },
        {
            "prompt": "Why should mutable defaults like list=[] be avoided as function parameters?",
            "options": [
                "They cause syntax errors",
                "The same list object is shared across calls",
                "Python converts them to tuples",
                "They cannot be indexed",
            ],
            "answer": "The same list object is shared across calls",
            "explanation": "Default argument values are evaluated once at function definition time.",
        },
        {
            "prompt": "Which keyword defines a function in Python?",
            "options": ["func", "function", "def", "lambda_def"],
            "answer": "def",
            "explanation": "Standard named functions in Python are defined using the 'def' keyword.",
        },
    ],
    "sql": [
        {
            "prompt": "Which SQL clause filters rows BEFORE GROUP BY aggregation occurs?",
            "options": ["HAVING", "WHERE", "ORDER BY", "LIMIT"],
            "answer": "WHERE",
            "explanation": "WHERE filters raw rows before grouping; HAVING filters aggregated groups.",
        },
        {
            "prompt": "What does a LEFT JOIN return when there is no match in the right table?",
            "options": [
                "Drops the left row completely",
                "Raises a foreign key error",
                "Keeps the left row with NULL values for right columns",
                "Duplicates the entire table",
            ],
            "answer": "Keeps the left row with NULL values for right columns",
            "explanation": "LEFT JOIN preserves every row from the left table and fills unmatched right columns with NULL.",
        },
        {
            "prompt": "Why are B-tree indexes added to foreign key or lookup columns?",
            "options": [
                "To make rows read-only",
                "To speed up WHERE, JOIN, and ORDER BY lookups",
                "To compress HTML templates",
                "To disable transactions",
            ],
            "answer": "To speed up WHERE, JOIN, and ORDER BY lookups",
            "explanation": "Indexes let the database locate matching rows without scanning the entire table.",
        },
    ],
    "flask": [
        {
            "prompt": "Why should CSRF tokens be included on state-changing POST forms in Flask?",
            "options": [
                "To speed up SQL queries",
                "To prevent unauthorized cross-site form submissions on behalf of a logged-in user",
                "To minify CSS assets",
                "To disable HTTPS cookies",
            ],
            "answer": "To prevent unauthorized cross-site form submissions on behalf of a logged-in user",
            "explanation": "CSRF protection verifies requests originated from your own rendered form.",
        },
        {
            "prompt": "Why does Gunicorn production startup avoid calling db.create_all() without migrations?",
            "options": [
                "db.create_all() deletes existing databases",
                "Multi-worker startup can race and it skips tracked schema migrations",
                "SQLite does not support Gunicorn",
                "Flask-WTF forbids it",
            ],
            "answer": "Multi-worker startup can race and it skips tracked schema migrations",
            "explanation": "Alembic/Flask-Migrate tracks schema versions safely across updates without erasing data.",
        },
        {
            "prompt": "How do Flask routes enforce per-user data isolation cleanly?",
            "options": [
                "Rely on hidden form fields only",
                "Filter every query by current_user.id ownership",
                "Store database passwords in HTML templates",
                "Use GET requests for deletes",
            ],
            "answer": "Filter every query by current_user.id ownership",
            "explanation": "Server-side ownership filters ensure one user cannot read or mutate another user's records.",
        },
    ],
}


def _try_openai_quiz(skill_name: str, topic_name: str, count: int) -> list[dict[str, Any]] | None:
    """Optionally generate structured quiz questions via OpenAI API if configured."""
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        return None

    prompt = (
        f"Create {count} concise multiple-choice study questions for Skill '{skill_name}' "
        f"and Topic '{topic_name}'. Return ONLY a JSON array of objects with keys: "
        '"prompt", "options" (4 strings), "answer" (exact string in options), "explanation".'
    )
    payload = json.dumps(
        {
            "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            "messages": [
                {"role": "system", "content": "You are a precise technical educator. Output strict JSON only."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.3,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["choices"][0]["message"]["content"].strip()
        if text.startswith("```"):
            text = text.strip("`").lstrip("json").strip()
        parsed = json.loads(text)
        valid = [
            q
            for q in parsed
            if isinstance(q, dict)
            and q.get("prompt")
            and isinstance(q.get("options"), list)
            and len(q["options"]) >= 2
            and q.get("answer") in q["options"]
            and q.get("explanation")
        ]
        return valid[:count] if valid else None
    except Exception:
        return None


def _build_generic_topic_questions(skill_name: str, topic_name: str, level: str) -> list[dict[str, Any]]:
    return [
        {
            "prompt": f"When studying '{topic_name}' in {skill_name} ({level}), what confirms true mastery?",
            "options": [
                "Reading notes passively once without coding or testing",
                "Solving practical examples, explaining concepts, and verifying edge cases",
                "Skipping prerequisites immediately to advanced topics",
                "Memorizing definitions without applying them",
            ],
            "answer": "Solving practical examples, explaining concepts, and verifying edge cases",
            "explanation": f"Active recall and applied practice on {topic_name} builds durable retention.",
        },
        {
            "prompt": f"If you score below 70% on a '{topic_name}' assessment, what should you do next?",
            "options": [
                "Mark the topic for spaced-repetition revision and review weak concepts",
                "Delete your completion history",
                "Disable study tracking",
                "Ignore prerequisites",
            ],
            "answer": "Mark the topic for spaced-repetition revision and review weak concepts",
            "explanation": "Revising weak concepts before moving forward prevents knowledge gaps later.",
        },
        {
            "prompt": f"Which practice strengthens retention after finishing a '{topic_name}' session?",
            "options": [
                "Testing yourself after 1-3 days using short recall questions",
                "Never revisiting the topic again",
                "Guessing without checking explanations",
                "Leaving all tasks unverified",
            ],
            "answer": "Testing yourself after 1-3 days using short recall questions",
            "explanation": "Spaced repetition reinforces memory much better than one-time cramming.",
        },
    ]


def generate_quiz_questions(
    skill: Skill,
    topic: Topic | None = None,
    count: int = 3,
) -> tuple[list[dict[str, Any]], str]:
    """Generate quiz questions from studied topics using AI (if configured) or curated bank."""
    topic_name = topic.name if topic else skill.name
    level = topic.level if topic else "Beginner"

    ai_questions = _try_openai_quiz(skill.name, topic_name, count)
    if ai_questions:
        return ai_questions, "ai"

    combined_key = f"{skill.name} {topic_name}".lower()
    matched: list[dict[str, Any]] = []
    for kw, questions in CURATED_BANK.items():
        if kw in combined_key:
            matched.extend(questions)

    if not matched:
        matched = _build_generic_topic_questions(skill.name, topic_name, level)

    return matched[:count], "curated"


def grade_quiz_submission(
    questions: list[dict[str, Any]],
    submitted_answers: dict[str, str],
) -> dict[str, Any]:
    """Grade quiz answers server-side and build explanations + revision flag."""
    total = len(questions)
    score = 0
    results: list[dict[str, Any]] = []

    for idx, q in enumerate(questions):
        chosen = (submitted_answers.get(f"q_{idx}") or "").strip()
        correct = q["answer"]
        is_correct = chosen == correct
        if is_correct:
            score += 1
        results.append(
            {
                "prompt": q["prompt"],
                "chosen": chosen or "No answer selected",
                "correct": correct,
                "is_correct": is_correct,
                "explanation": q["explanation"],
            }
        )

    pct = round((score / total) * 100) if total > 0 else 0
    return {
        "score": score,
        "total": total,
        "percentage": pct,
        "needs_revision": pct < 70,
        "results": results,
    }
