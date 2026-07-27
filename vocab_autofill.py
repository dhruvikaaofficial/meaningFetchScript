"""
Notion Vocabulary Auto-Filler (Gemini-powered, free tier)
===========================================================
Watches your Notion vocabulary database for new words and
automatically fills in the Meaning and Example Sentence columns
using the Google Gemini API free tier.

Setup:
  1. pip install -r requirements.txt
  2. cp .env.example .env and fill in your values
  3. Run: python vocab_autofill.py
  4. Add words in Notion — meanings + example sentences appear within seconds

Press Ctrl+C to stop.
"""

import os
import requests
import json
import re
import time
import sys

try:
    from dotenv import load_dotenv
    load_dotenv()  # reads a local .env file into the environment, if present
except ImportError:
    pass  # dotenv is optional — you can also just export the vars in your shell

# ──────────────────────────────────────────────
# CONFIG — pulled from environment variables, not hardcoded.
# Set these in a local .env file (see .env.example) or your shell:
#   NOTION_TOKEN, NOTION_DATABASE_ID, GEMINI_API_KEY
# ──────────────────────────────────────────────
NOTION_TOKEN   = os.environ.get("NOTION_TOKEN", "")
DATABASE_ID    = os.environ.get("NOTION_DATABASE_ID", "1c5cda35-5af6-838c-ad88-013c2d38672d")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
# ──────────────────────────────────────────────

POLL_INTERVAL = 5  # seconds between checks

# Free-tier Gemini model. gemini-flash-lite-latest has the highest free
# daily quota if you ever hit rate limits with this one.
GEMINI_MODEL = "gemini-flash-latest"
GEMINI_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)

NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_TOKEN}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}


def get_unfilled_words():
    """Find rows where Word exists but Meaning is empty."""
    url = f"https://api.notion.com/v1/databases/{DATABASE_ID}/query"
    payload = {
        "filter": {
            "and": [
                {"property": "Word", "title": {"is_not_empty": True}},
                {"property": "Meaning", "rich_text": {"is_empty": True}},
            ]
        }
    }
    resp = requests.post(url, headers=NOTION_HEADERS, json=payload)
    resp.raise_for_status()
    results = resp.json().get("results", [])

    words = []
    for page in results:
        title_parts = page["properties"]["Word"]["title"]
        if title_parts:
            word = title_parts[0]["plain_text"].strip()
            if word:
                words.append({"id": page["id"], "word": word})
    return words


def _extract_json(text):
    """Pull a JSON object out of a model response, tolerating stray
    markdown fences or preamble text the model might add."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        return json.loads(match.group(0))

    raise ValueError(f"No JSON object found in model output: {text[:200]!r}")


def lookup_with_gemini(word):
    """Ask Gemini for a clear meaning and a genuinely useful, vivid
    example sentence for the word."""
    prompt = (
        f'Look up the word or phrase "{word}" for a vocabulary flashcard.\n\n'
        "Return ONLY a JSON object with exactly these two keys:\n"
        '- "meaning": A clear, natural-sounding definition (1-2 sentences). '
        "Start with the part of speech in parentheses, e.g. \"(adj.)\". "
        "If the word has more than one common sense, cover the most useful "
        "1-2 senses, not an exhaustive list.\n"
        '- "example": ONE natural, vivid, memorable sentence that uses the '
        "word the way a fluent speaker actually would. Prefer a sentence "
        "with concrete, specific detail (a scene, a person, a moment) over "
        "a generic or textbook-sounding one — something that helps the "
        "meaning stick in memory. Keep it to a single sentence, and make "
        "sure the word's meaning is clear from context alone.\n\n"
        "Respond with raw JSON only — no markdown fences, no preamble, "
        "no commentary before or after."
    )

    resp = requests.post(
        GEMINI_URL,
        params={"key": GEMINI_API_KEY},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 400,
            },
        },
    )
    resp.raise_for_status()
    data = resp.json()

    try:
        text = data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        raise ValueError(f"Unexpected Gemini response shape: {data}")

    parsed = _extract_json(text)

    if "meaning" not in parsed or "example" not in parsed:
        raise ValueError(f"Malformed response for '{word}': {parsed}")
    return parsed


def update_notion_page(page_id, meaning, example):
    """Update the Meaning and Example Sentence columns in Notion."""
    url = f"https://api.notion.com/v1/pages/{page_id}"
    payload = {
        "properties": {
            "Meaning": {"rich_text": [{"text": {"content": meaning}}]},
            "Example Sentence": {"rich_text": [{"text": {"content": example}}]},
        }
    }
    resp = requests.patch(url, headers=NOTION_HEADERS, json=payload)
    resp.raise_for_status()


def run():
    print("=" * 50)
    print("  Notion Vocabulary Auto-Filler (Gemini-powered)")
    print("=" * 50)

    if not NOTION_TOKEN:
        print("\n✗ NOTION_TOKEN is not set.")
        print("  Add it to a local .env file or export it in your shell.")
        print("  Create one at https://www.notion.so/my-integrations")
        sys.exit(1)

    if not GEMINI_API_KEY:
        print("\n✗ GEMINI_API_KEY is not set.")
        print("  Add it to a local .env file or export it in your shell.")
        print("  Get a free one at https://aistudio.google.com/apikey")
        sys.exit(1)

    print(f"\n  Database : {DATABASE_ID[:8]}...")
    print(f"  Model    : {GEMINI_MODEL} (free tier)")
    print(f"  Polling  : every {POLL_INTERVAL}s")
    print(f"\n  Add words in Notion. Meanings will appear automatically.")
    print(f"  Press Ctrl+C to stop.\n")
    print("-" * 50)

    while True:
        try:
            unfilled = get_unfilled_words()

            for entry in unfilled:
                word = entry["word"]
                page_id = entry["id"]
                print(f"\n→ Found: \"{word}\"")

                try:
                    result = lookup_with_gemini(word)
                    update_notion_page(page_id, result["meaning"], result["example"])
                    print(f"  ✓ Filled meaning + example")
                except requests.exceptions.HTTPError as e:
                    if e.response is not None and e.response.status_code == 429:
                        print("  ✗ Hit Gemini free-tier rate limit — will retry next cycle")
                    else:
                        print(f"  ✗ Error: {e}")
                except Exception as e:
                    print(f"  ✗ Error: {e}")

            time.sleep(POLL_INTERVAL)

        except KeyboardInterrupt:
            print("\n\nStopped.")
            break
        except Exception as e:
            print(f"\n  ✗ Connection error: {e}")
            print(f"  Retrying in 10s...")
            time.sleep(10)


if __name__ == "__main__":
    run()
