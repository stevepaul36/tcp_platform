"""
LLM Service — OpenRouter API integration for TCP Platform automation.

Uses a waterfall of free OpenRouter models (exact slugs confirmed March 2026):
  1. openai/gpt-oss-120b:free                 — 120B, strongest reasoning
  2. nvidia/nemotron-3-super-120b-a12b:free   — 120B MoE, 262K ctx
  3. meta-llama/llama-3.3-70b-instruct:free   — 70B, 131K ctx, very reliable
  4. nousresearch/hermes-3-llama-3.1-405b:free — 405B fine-tune, 131K ctx
  5. google/gemma-3-27b-it:free               — 27B, 131K ctx
  6. stepfun/step-3.5-flash:free              — 256K ctx, MoE
  7. z-ai/glm-4.5-air:free                   — 131K ctx
  8. minimax/minimax-m2.5:free               — 197K ctx, last resort

On 400 (bad slug), 404, 429, 502/503 the service automatically moves to the next model.

Provides:
  - Task generation from a use-case description
  - Course generation / structured extraction from an external URL
  - Course suggestion (dedup) for a given task description
  - Duplicate course detection
  - Multi-URL scraping + AI course-group structure generation
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
import urllib.error
from typing import Any

logger = logging.getLogger('tcp.llm')

# ── Model waterfall (tried in order on 429 / 404 / upstream errors) ────────────
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"

# All confirmed-live free models on OpenRouter (March 2026).
# Ordered by context size + reasoning quality. Automatically falls back down
# the list on 429 rate-limit, 404 model-not-found, or upstream provider errors.
FREE_MODELS = [
    # Exact slugs confirmed live on OpenRouter free tier (March 2026).
    # Ordered: largest/most capable first. Fallback moves down the list
    # on any 400/404/429/5xx error automatically.
    "openai/gpt-oss-120b:free",                   # 120B — strongest reasoning
    "nvidia/nemotron-3-super-120b-a12b:free",      # 120B MoE, 262K ctx
    "meta-llama/llama-3.3-70b-instruct:free",      # 70B, 131K ctx, reliable
    "nousresearch/hermes-3-llama-3.1-405b:free",   # 405B fine-tune, 131K ctx
    "google/gemma-3-27b-it:free",                  # 27B, 131K ctx
    "stepfun/step-3.5-flash:free",                 # 256K ctx, MoE
    "z-ai/glm-4.5-air:free",                       # 131K ctx
    "minimax/minimax-m2.5:free",                   # 197K ctx — last resort
]

# Keep legacy constant so any external code that imported it still works
OPENROUTER_MODEL = FREE_MODELS[0]

# HTTP status codes that mean "try the next model"
# 400 = invalid model ID (slug changed), 404 = removed, 429 = rate-limited
_RETRY_CODES = {400, 404, 429, 500, 502, 503}


# ── Internal helpers ───────────────────────────────────────────────────────────

def _get_api_key() -> str:
    from flask import current_app
    key = current_app.config.get('OPENROUTER_API_KEY', '')
    if not key:
        raise ValueError(
            "OPENROUTER_API_KEY is not configured. "
            "Set it in Render Environment Variables or your .env file."
        )
    return key


def _parse_json(raw: str) -> Any:
    """Strip markdown fences and parse JSON safely."""
    raw = raw.strip()
    raw = re.sub(r'^```json\s*', '', raw, flags=re.MULTILINE)
    raw = re.sub(r'^```\s*',    '', raw, flags=re.MULTILINE)
    raw = re.sub(r'\s*```$',    '', raw)
    return json.loads(raw.strip())


def _call_model(model: str, prompt: str, max_tokens: int, api_key: str) -> str:
    """Single attempt against one model. Raises RuntimeError on any failure."""
    payload = json.dumps({
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
    }).encode('utf-8')

    req = urllib.request.Request(
        OPENROUTER_API_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type":  "application/json",
            "HTTP-Referer":  "https://tcp-platform.onrender.com",
            "X-Title":       "TCP Internship Platform",
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode('utf-8', errors='ignore')
        raise RuntimeError(f"HTTP {exc.code}: {body[:300]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Connection error: {exc.reason}") from exc

    try:
        return data['choices'][0]['message']['content']
    except (KeyError, IndexError) as exc:
        raise RuntimeError(f"Unexpected response shape: {data}") from exc


def _call(prompt: str, max_tokens: int = 800) -> str:
    """
    Send a prompt to OpenRouter with automatic model fallback.

    Falls through FREE_MODELS in order on any retriable error:
      - 429  rate-limited / quota exceeded
      - 404  model no longer available on OpenRouter
      - 502/503/500  provider upstream errors
    Raises RuntimeError only if every model fails.
    """
    api_key = _get_api_key()
    last_error: Exception | None = None

    for idx, model in enumerate(FREE_MODELS):
        try:
            logger.debug("LLM attempt %d/%d — model: %s", idx + 1, len(FREE_MODELS), model)
            result = _call_model(model, prompt, max_tokens, api_key)
            if idx > 0:
                logger.info("LLM succeeded on fallback model: %s", model)
            return result
        except RuntimeError as exc:
            err_str = str(exc)
            last_error = exc

            # Check HTTP status code from error string
            retriable = any(f"HTTP {code}" in err_str for code in _RETRY_CODES)
            # Also catch semantic keywords from OpenRouter error bodies
            retriable = retriable or any(kw in err_str.lower() for kw in (
                "rate", "quota", "upstream", "provider", "no endpoints",
                "temporarily", "overloaded", "unavailable",
                "not a valid model", "invalid model",
            ))

            if retriable:
                logger.warning(
                    "Model %s failed (attempt %d/%d): %s — trying next model",
                    model, idx + 1, len(FREE_MODELS), err_str[:140]
                )
                if idx < len(FREE_MODELS) - 1:
                    time.sleep(1)
                continue
            else:
                # Non-retriable (bad API key, malformed payload) — stop immediately
                raise

    raise RuntimeError(
        f"All {len(FREE_MODELS)} LLM models failed. Last error: {last_error}"
    )


# ── Public API ─────────────────────────────────────────────────────────────────

def generate_task_from_use_case(use_case: str, intern_name: str = '') -> dict:
    """
    Auto-generate a structured task from a plain-English use-case description.

    Returns dict with keys:
        title, description, priority, credits, suggested_course_keywords
    On failure returns {'error': str}.
    """
    prompt = (
        "You are a task manager for a software internship platform called TCP.\n"
        f"A team member described this use case: \"{use_case}\"\n"
        f"Intern name (if known): {intern_name or 'not specified'}\n\n"
        "Return ONLY valid JSON — no markdown, no explanation — with exactly these keys:\n"
        "{\n"
        '  "title": "short action-oriented task title (max 80 chars)",\n'
        '  "description": "detailed task with clear deliverables (150-300 chars)",\n'
        '  "priority": "normal",\n'
        '  "credits": 20,\n'
        '  "suggested_course_keywords": ["keyword1", "keyword2"]\n'
        "}\n"
        "priority must be one of: normal, high, urgent\n"
        "credits must be an integer between 10 and 50\n"
        "suggested_course_keywords: list of 1-3 relevant learning topics"
    )
    try:
        raw    = _call(prompt, max_tokens=600)
        result = _parse_json(raw)
        required = {'title', 'description', 'priority', 'credits', 'suggested_course_keywords'}
        missing  = required - set(result.keys())
        if missing:
            raise ValueError(f"LLM response missing keys: {missing}")
        result['priority'] = result['priority'] if result['priority'] in ('normal', 'high', 'urgent') else 'normal'
        result['credits']  = max(10, min(50, int(result.get('credits', 20))))
        return result
    except Exception as exc:
        logger.exception("generate_task_from_use_case failed: %s", exc)
        return {"error": str(exc)}


def generate_course_from_url(url: str) -> dict:
    """
    Analyze a course URL (freeCodeCamp, Udemy, YouTube, etc.) and return
    a structured course definition ready to populate the creation form.

    Returns dict with keys:
        title, description, category, difficulty, content_type,
        duration_minutes, credits, learning_objectives, modules
    On failure returns {'error': str}.
    """
    prompt = (
        "You are a curriculum designer for a software internship platform called TCP.\n"
        f"Analyze this course URL and extract structured course metadata: {url}\n\n"
        "Infer content from the URL domain, path, and keywords.\n"
        "For freeCodeCamp URLs: infer the curriculum track (JavaScript, Python, APIs, etc.).\n"
        "For YouTube URLs: infer the topic from title keywords in the URL.\n\n"
        "Return ONLY valid JSON — no markdown, no explanation — with exactly these keys:\n"
        "{\n"
        '  "title": "clear descriptive course title",\n'
        '  "description": "2-3 sentence summary of what learners will achieve",\n'
        '  "category": "Programming | Web Development | Data Science | DevOps | Design | Soft Skills | General",\n'
        '  "difficulty": "beginner | intermediate | advanced",\n'
        '  "content_type": "video | text | mixed",\n'
        '  "duration_minutes": 60,\n'
        '  "credits": 20,\n'
        '  "learning_objectives": ["objective 1", "objective 2", "objective 3"],\n'
        '  "modules": [\n'
        '    {"title": "Module 1", "type": "video", "description": "brief desc"},\n'
        '    {"title": "Module 2", "type": "text",  "description": "brief desc"}\n'
        '  ]\n'
        "}\n"
        "credits: integer 10-50. duration_minutes: realistic integer.\n"
        "learning_objectives: 3-5 strings. modules: 3-8 items. type: video | text | exercise"
    )
    try:
        raw    = _call(prompt, max_tokens=1200)
        result = _parse_json(raw)
        result['difficulty']    = result.get('difficulty', 'beginner')
        if result['difficulty'] not in ('beginner', 'intermediate', 'advanced'):
            result['difficulty'] = 'beginner'
        result['content_type']  = result.get('content_type', 'video')
        if result['content_type'] not in ('video', 'text', 'mixed'):
            result['content_type'] = 'mixed'
        result['credits']          = max(10, min(50, int(result.get('credits', 20))))
        result['duration_minutes'] = max(1,  int(result.get('duration_minutes', 60)))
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
    Given a task description and existing published courses, return IDs of
    relevant courses — enabling task-to-course mapping and dedup.

    existing_courses: list of dicts with keys: id, title, category, description
    Returns: list of course IDs (ints). Empty list on no match or error.
    """
    if not existing_courses:
        return []

    course_lines = "\n".join(
        f"- ID:{c['id']} | {c['title']} | Category:{c.get('category','General')} | {str(c.get('description',''))[:80]}"
        for c in existing_courses[:50]
    )
    prompt = (
        f"Task description: \"{task_description}\"\n\n"
        f"Existing courses:\n{course_lines}\n\n"
        "Return ONLY a valid JSON array of integer course IDs that are directly relevant.\n"
        "Maximum 3 IDs. Return [] if none match.\n"
        "Example: [12, 47] or []"
    )
    try:
        raw    = _call(prompt, max_tokens=100)
        result = _parse_json(raw)
        if not isinstance(result, list):
            return []
        return [int(x) for x in result if isinstance(x, (int, str)) and str(x).isdigit()]
    except Exception as exc:
        logger.exception("suggest_courses_for_task failed: %s", exc)
        return []


def check_duplicate_course(title: str, description: str, existing_courses: list[dict]) -> dict:
    """
    Check if a proposed course likely duplicates an existing one.

    Returns: {"is_duplicate": bool, "similar_course_ids": [int], "reason": str}
    """
    if not existing_courses:
        return {"is_duplicate": False, "similar_course_ids": [], "reason": "No existing courses."}

    course_lines = "\n".join(
        f"- ID:{c['id']} | {c['title']} | {str(c.get('description',''))[:60]}"
        for c in existing_courses[:50]
    )
    prompt = (
        f"New course title: \"{title}\"\n"
        f"New course description: \"{description}\"\n\n"
        f"Existing courses:\n{course_lines}\n\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "is_duplicate": false,\n'
        '  "similar_course_ids": [],\n'
        '  "reason": "brief explanation"\n'
        "}"
    )
    try:
        raw    = _call(prompt, max_tokens=200)
        result = _parse_json(raw)
        result['is_duplicate'] = bool(result.get('is_duplicate', False))
        if not isinstance(result.get('similar_course_ids'), list):
            result['similar_course_ids'] = []
        return result
    except Exception as exc:
        logger.exception("check_duplicate_course failed: %s", exc)
        return {"is_duplicate": False, "similar_course_ids": [], "reason": f"Check failed: {exc}"}


# ── URL Scraping & AI Course-Group Generator ───────────────────────────────────

def scrape_url_content(url: str, timeout: int = 10) -> dict:
    """
    Fetch a URL and extract meaningful text content from it.

    Returns:
        {
            "url": str,
            "title": str,
            "text": str,          # cleaned body text (first 3000 chars)
            "has_video": bool,    # detected video embeds / iframes
            "success": bool,
            "error": str | None
        }
    """
    import html
    import re as _re

    result = {"url": url, "title": "", "text": "", "has_video": False, "success": False, "error": None}
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (compatible; TCPBot/1.0; +https://tcp-platform.onrender.com)"
                ),
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read(200_000)          # cap at 200 KB
            charset = "utf-8"
            ctype = resp.headers.get("Content-Type", "")
            if "charset=" in ctype:
                charset = ctype.split("charset=")[-1].split(";")[0].strip()
            body = raw_bytes.decode(charset, errors="replace")

        # Extract <title>
        title_m = _re.search(r"<title[^>]*>(.*?)</title>", body, _re.IGNORECASE | _re.DOTALL)
        if title_m:
            result["title"] = html.unescape(title_m.group(1).strip())[:200]

        # Detect video embeds
        if _re.search(
            r'<(iframe|video|embed)[^>]*(youtube|vimeo|youtu\.be|dailymotion|loom)',
            body, _re.IGNORECASE
        ):
            result["has_video"] = True

        # Strip scripts, styles, nav, footer, header
        clean = _re.sub(r"<(script|style|nav|footer|header|noscript)[^>]*>.*?</\1>",
                        " ", body, flags=_re.DOTALL | _re.IGNORECASE)
        # Strip all remaining tags
        clean = _re.sub(r"<[^>]+>", " ", clean)
        # Decode HTML entities
        clean = html.unescape(clean)
        # Collapse whitespace
        clean = _re.sub(r"\s+", " ", clean).strip()

        result["text"] = clean[:3000]
        result["success"] = True

    except Exception as exc:
        result["error"] = str(exc)

    return result


def analyze_urls_and_generate_course_group(urls: list[str]) -> dict:
    """
    Scrape multiple URLs and use the LLM to generate a structured course-group plan.

    Returns a dict with this shape:
    {
        "group_title": "...",
        "group_description": "...",
        "content_type": "text" | "video" | "mixed",
        "credits": 30,
        "modules": [
            {
                "title": "...",
                "description": "...",
                "content_type": "video" | "text" | "mixed",
                "source_url": "https://...",
                "credits": 10,
                "is_sub_group": false,        # true → create as child CourseGroup
                "sub_modules": []             # only if is_sub_group == true
            },
            ...
        ]
    }
    """
    scraped = [scrape_url_content(u) for u in urls[:8]]   # cap at 8 URLs

    url_summaries = []
    for i, s in enumerate(scraped, 1):
        if s["success"]:
            ctype = "video+text" if s["has_video"] else "text"
            url_summaries.append(
                f"--- URL {i}: {s['url']}\n"
                f"Title: {s['title']}\n"
                f"Content type detected: {ctype}\n"
                f"Body excerpt:\n{s['text'][:800]}\n"
            )
        else:
            url_summaries.append(
                f"--- URL {i}: {s['url']}\n"
                f"(Scrape failed: {s['error']})\n"
            )

    combined = "\n".join(url_summaries)

    prompt = (
        "You are a curriculum designer for a tech internship platform (Center of Excellence for AI).\n"
        "You have been given scraped content from several learning resource URLs.\n"
        "Your job is to organise these into a structured course group with modules.\n\n"
        "SCRAPED CONTENT:\n"
        f"{combined}\n\n"
        "INSTRUCTIONS:\n"
        "1. Create ONE top-level course group that covers all the URLs.\n"
        "2. Each URL typically becomes one module. If two URLs are tightly related, "
        "group them as sub_modules inside a parent module (set is_sub_group: true).\n"
        "3. Detect content_type per module: 'video' if it has video embeds, "
        "'text' if article/docs, 'mixed' if both.\n"
        "4. Assign realistic credits: 5-15 per text module, 10-20 per video module.\n"
        "5. Return ONLY valid JSON matching this exact schema (no markdown, no preamble):\n"
        "{\n"
        '  "group_title": "string",\n'
        '  "group_description": "string",\n'
        '  "content_type": "text|video|mixed",\n'
        '  "credits": 0,\n'
        '  "modules": [\n'
        "    {\n"
        '      "title": "string",\n'
        '      "description": "string",\n'
        '      "content_type": "text|video|mixed",\n'
        '      "source_url": "string",\n'
        '      "credits": 10,\n'
        '      "is_sub_group": false,\n'
        '      "sub_modules": []\n'
        "    }\n"
        "  ]\n"
        "}\n"
    )

    try:
        raw = _call(prompt, max_tokens=1800)
        plan = _parse_json(raw)

        # Normalise / validate
        plan.setdefault("group_title", "AI Learning Group")
        plan.setdefault("group_description", "")
        plan.setdefault("content_type", "mixed")
        plan.setdefault("credits", 0)
        plan.setdefault("modules", [])

        for mod in plan["modules"]:
            mod.setdefault("title", "Module")
            mod.setdefault("description", "")
            mod.setdefault("content_type", "text")
            mod.setdefault("source_url", "")
            mod.setdefault("credits", 10)
            mod.setdefault("is_sub_group", False)
            mod.setdefault("sub_modules", [])

        # Attach scrape metadata so the caller can show content-type badges
        plan["_scraped_meta"] = [
            {"url": s["url"], "title": s["title"],
             "has_video": s["has_video"], "success": s["success"]}
            for s in scraped
        ]
        return plan

    except Exception as exc:
        logger.exception("analyze_urls_and_generate_course_group failed: %s", exc)
        return {
            "error": str(exc),
            "group_title": "",
            "group_description": "",
            "content_type": "mixed",
            "credits": 0,
            "modules": [],
        }
