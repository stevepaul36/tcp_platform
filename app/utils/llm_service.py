"""
LLM Service — Anthropic Claude integration for TCP Platform automation.

Provides:
  - Task generation from a use-case description
  - Course generation / structured extraction from an external URL
  - Course suggestion (dedup) for a given task description
  - Error-safe wrappers that always return dicts so callers never crash
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger('tcp.llm')

# ── Internal helper ────────────────────────────────────────────────────────────

def _client():
    """Lazy-import Anthropic and return a configured client."""
    try:
        import anthropic
        from flask import current_app
        api_key = current_app.config.get('ANTHROPIC_API_KEY', '')
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is not configured.")
        return anthropic.Anthropic(api_key=api_key)
    except ImportError as exc:
        raise RuntimeError("anthropic package not installed. Run: pip install anthropic") from exc


def _parse_json(raw: str) -> Any:
    """Strip markdown fences and parse JSON."""
    raw = raw.strip()
    raw = re.sub(r'^```json\s*', '', raw)
    raw = re.sub(r'^```\s*', '', raw)
    raw = re.sub(r'\s*```$', '', raw)
    return json.loads(raw)


def _call(prompt: str, max_tokens: int = 800) -> str:
    """Send a prompt to Claude and return the text response."""
    client = _client()
    msg = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}]
    )
    return msg.content[0].text


# ── Public API ─────────────────────────────────────────────────────────────────

def generate_task_from_use_case(use_case: str, intern_name: str = '') -> dict:
    """
    Auto-generate a structured task from a plain-English use-case description.

    Returns dict with keys:
        title, description, priority, credits, suggested_course_keywords
    On any failure returns an error dict with key 'error'.
    """
    prompt = f"""You are a task manager for a software internship platform called TCP.
A team member has described a use case. Create a well-defined intern task from it.

Use case: "{use_case}"
Intern name (if known): {intern_name or 'not specified'}

Return ONLY valid JSON (no markdown, no explanation) with exactly these keys:
{{
  "title": "short action-oriented task title (max 80 chars)",
  "description": "detailed task description with clear deliverables (150-300 chars)",
  "priority": "normal",
  "credits": 20,
  "suggested_course_keywords": ["keyword1", "keyword2"]
}}

priority must be one of: normal, high, urgent
credits must be an integer between 10 and 50
suggested_course_keywords: list of 1-3 strings that describe relevant learning topics"""

    try:
        raw = _call(prompt, max_tokens=600)
        result = _parse_json(raw)
        # Validate required keys
        required = {'title', 'description', 'priority', 'credits', 'suggested_course_keywords'}
        missing = required - set(result.keys())
        if missing:
            raise ValueError(f"LLM response missing keys: {missing}")
        result['priority'] = result['priority'] if result['priority'] in ('normal', 'high', 'urgent') else 'normal'
        result['credits'] = max(10, min(50, int(result.get('credits', 20))))
        return result
    except Exception as exc:
        logger.exception("generate_task_from_use_case failed: %s", exc)
        return {"error": str(exc)}


def generate_course_from_url(url: str) -> dict:
    """
    Analyze a course URL (e.g. freeCodeCamp, Udemy, YouTube) and return
    a structured course definition ready to populate the course creation form.

    Returns dict with keys:
        title, description, category, difficulty, content_type,
        duration_minutes, credits, learning_objectives, modules
    On any failure returns an error dict with key 'error'.
    """
    prompt = f"""You are a curriculum designer for a software internship platform called TCP.
Analyze the following course URL and extract structured course metadata from it.

URL: {url}

Infer content from the URL domain, path, and any keywords you can identify.
For freeCodeCamp links infer the curriculum track (e.g. JavaScript, Python, APIs).
For YouTube links infer the topic from the video title keywords in the URL.

Return ONLY valid JSON (no markdown, no explanation) with exactly these keys:
{{
  "title": "clear descriptive course title",
  "description": "2-3 sentence summary of what learners will achieve",
  "category": "one of: Programming, Web Development, Data Science, DevOps, Design, Soft Skills, General",
  "difficulty": "one of: beginner, intermediate, advanced",
  "content_type": "one of: video, text, mixed",
  "duration_minutes": 60,
  "credits": 20,
  "learning_objectives": ["objective 1", "objective 2", "objective 3"],
  "modules": [
    {{"title": "Module 1 title", "type": "video", "description": "brief description"}},
    {{"title": "Module 2 title", "type": "text", "description": "brief description"}}
  ]
}}

credits must be an integer between 10 and 50.
duration_minutes must be a realistic integer estimate.
learning_objectives: list of 3-5 strings.
modules: list of 3-8 module objects. type must be: video, text, or exercise."""

    try:
        raw = _call(prompt, max_tokens=1200)
        result = _parse_json(raw)
        # Validate + sanitize
        result['difficulty'] = result.get('difficulty', 'beginner')
        if result['difficulty'] not in ('beginner', 'intermediate', 'advanced'):
            result['difficulty'] = 'beginner'
        result['content_type'] = result.get('content_type', 'video')
        if result['content_type'] not in ('video', 'text', 'mixed'):
            result['content_type'] = 'mixed'
        result['credits'] = max(10, min(50, int(result.get('credits', 20))))
        result['duration_minutes'] = max(1, int(result.get('duration_minutes', 60)))
        if not isinstance(result.get('learning_objectives'), list):
            result['learning_objectives'] = []
        if not isinstance(result.get('modules'), list):
            result['modules'] = []
        return result
    except Exception as exc:
        logger.exception("generate_course_from_url failed: %s", exc)
        return {"error": str(exc)}


def suggest_courses_for_task(task_description: str, existing_courses: list[dict]) -> list[int]:
    """
    Given a task description and a list of existing courses, return IDs of
    courses that are relevant — enabling dedup and task-to-course mapping.

    existing_courses: list of dicts with keys: id, title, category, description
    Returns: list of course IDs (ints). Empty list if none match or on error.
    """
    if not existing_courses:
        return []

    course_lines = "\n".join(
        f"- ID:{c['id']} | {c['title']} | Category:{c.get('category','General')} | {str(c.get('description',''))[:80]}"
        for c in existing_courses[:50]  # cap at 50 to avoid token overflow
    )

    prompt = f"""You are a course recommender for a software internship platform.

Task description: "{task_description}"

Existing courses:
{course_lines}

Return ONLY a valid JSON array of integer course IDs that are directly relevant to this task.
Maximum 3 IDs. Return an empty array [] if no courses match well.
Example: [12, 47] or []"""

    try:
        raw = _call(prompt, max_tokens=100)
        result = _parse_json(raw)
        if not isinstance(result, list):
            return []
        return [int(x) for x in result if str(x).isdigit() or isinstance(x, int)]
    except Exception as exc:
        logger.exception("suggest_courses_for_task failed: %s", exc)
        return []


def check_duplicate_course(title: str, description: str, existing_courses: list[dict]) -> dict:
    """
    Check if a proposed new course likely duplicates an existing one.

    Returns dict:
      { "is_duplicate": bool, "similar_course_ids": [int], "reason": str }
    """
    if not existing_courses:
        return {"is_duplicate": False, "similar_course_ids": [], "reason": "No existing courses."}

    course_lines = "\n".join(
        f"- ID:{c['id']} | {c['title']} | {str(c.get('description',''))[:60]}"
        for c in existing_courses[:50]
    )

    prompt = f"""Check if this new course is a likely duplicate of any existing course.

New course title: "{title}"
New course description: "{description}"

Existing courses:
{course_lines}

Return ONLY valid JSON:
{{
  "is_duplicate": false,
  "similar_course_ids": [],
  "reason": "brief explanation"
}}"""

    try:
        raw = _call(prompt, max_tokens=200)
        result = _parse_json(raw)
        result['is_duplicate'] = bool(result.get('is_duplicate', False))
        if not isinstance(result.get('similar_course_ids'), list):
            result['similar_course_ids'] = []
        return result
    except Exception as exc:
        logger.exception("check_duplicate_course failed: %s", exc)
        return {"is_duplicate": False, "similar_course_ids": [], "reason": f"Check failed: {exc}"}
