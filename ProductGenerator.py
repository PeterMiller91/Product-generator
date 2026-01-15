"""
ProductGenerator.py — Streamlit MVP: Digital Product Builder

Fix included:
- Robust JSON extraction from LLM output to prevent "Extra data" JSON parsing errors.
  - Prefer ```json ... ``` fenced block
  - Fallback: first balanced {...} or [...] extraction (string-safe)

Notes:
- Designed for Streamlit Cloud or local use.
- Uses SQLite (app.db by default).
- Auth: simple email + password (bcrypt).
- Optional Notion export (requires NOTION_TOKEN + NOTION_DATABASE_ID).
- Canva export is "assisted" via template link + generated page plan inside blueprint.

Environment / Secrets:
- OPENAI_API_KEY (required)
- APP_SECRET (recommended)
- DB_PATH (optional)
- NOTION_TOKEN (optional)
- NOTION_DATABASE_ID (optional)
"""

import os
import re
import json
import time
import sqlite3
import hashlib
from dataclasses import dataclass
from typing import List, Optional, Literal, Dict, Any, Tuple

import streamlit as st
from pydantic import BaseModel, Field, ValidationError

import bcrypt

# OpenAI (openai>=1.0.0)
from openai import OpenAI

# Optional Notion
try:
    from notion_client import Client as NotionClient
except Exception:
    NotionClient = None


# ---------------------------
# App Config
# ---------------------------
APP_TITLE = "Digital Product Builder (MVP)"

def _get_secret(key: str, default: str = "") -> str:
    """Reads from ENV first, then Streamlit secrets, else default."""
    v = os.getenv(key)
    if v is not None and str(v).strip() != "":
        return v
    try:
        if key in st.secrets and str(st.secrets[key]).strip() != "":
            return str(st.secrets[key])
    except Exception:
        pass
    return default

DB_PATH = _get_secret("DB_PATH", "app.db")
APP_SECRET = _get_secret("APP_SECRET", "change-me-please")

OPENAI_API_KEY = _get_secret("OPENAI_API_KEY", "")
NOTION_TOKEN = _get_secret("NOTION_TOKEN", "")
NOTION_DATABASE_ID = _get_secret("NOTION_DATABASE_ID", "")

# ---------------------------
# Price & Formats
# ---------------------------
PRICE_TIERS = {
    "Low (9,99–39)": {
        "tier": "low",
        "prices": [9.99, 19, 29, 39],
        "formats": ["Onepager", "Checklist", "PDF-Guide", "Mini-Template"],
        "min_design_pages": 8,
        "min_modules": 6,
    },
    "Mid (49–299)": {
        "tier": "mid",
        "prices": [49, 79, 99, 149, 199, 299],
        "formats": ["Workbook", "Mini-Kurs", "E-Mail-Kurs", "Notion-System"],
        "min_design_pages": 12,
        "min_modules": 6,
    },
    "High (499–999)": {
        "tier": "high",
        "prices": [499, 799, 999],
        "formats": ["Coaching-Paket", "Mentoring", "Großer Videokurs"],
        "min_design_pages": 16,
        "min_modules": 6,
    },
}

# ---------------------------
# Pydantic models (Schemas)
# ---------------------------
PriceTier = Literal["low", "mid", "high"]

class ScoreBreakdown(BaseModel):
    market_pull: int = Field(ge=0, le=5)
    monetization: int = Field(ge=0, le=5)
    feasibility: int = Field(ge=0, le=5)
    differentiation: int = Field(ge=0, le=5)
    funnel_fit: int = Field(ge=0, le=5)
    distribution_fit: int = Field(ge=0, le=5)
    reasoning: str

class ProductIdea(BaseModel):
    product_name: str
    price: float
    price_tier: PriceTier
    format: str
    promise: str
    target_segment: str
    core_problem: str
    unique_mechanism: str
    deliverables: List[str]
    time_to_build_hours: float
    funnel_fit: str
    reels_hooks: List[str] = Field(min_length=10, max_length=10)
    newsletter_angle: str
    score_breakdown: ScoreBreakdown
    vitality_score: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
    red_flags: List[str] = []

class Module(BaseModel):
    title: str
    outcome: str
    bullets: List[str] = Field(min_length=3)

class PagePlan(BaseModel):
    page: int
    headline: str
    bullets: List[str] = Field(min_length=2)

class LandingCopy(BaseModel):
    hero: str
    benefits: List[str] = Field(min_length=5)
    bullets: List[str] = Field(min_length=7)
    objections: List[str] = Field(min_length=5)
    faq: List[str] = Field(min_length=5)
    cta: str

class ReelsPack(BaseModel):
    hooks: List[str] = Field(min_length=10)
    script_outline: List[str] = Field(min_length=7)
    captions: List[str] = Field(min_length=5)

class NewsletterPack(BaseModel):
    subject_lines: List[str] = Field(min_length=8)
    outline: List[str] = Field(min_length=7)
    full_draft: str

class FunnelPack(BaseModel):
    entry: str
    tripwire: str
    core: str
    upsell: str
    kpis: List[str] = Field(min_length=5)

class BlueprintScore(BaseModel):
    score_breakdown: ScoreBreakdown
    vitality_score: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
    red_flags: List[str] = []

class ProductBlueprint(BaseModel):
    title_variants: List[str] = Field(min_length=5, max_length=5)
    product_structure: List[Module] = Field(min_length=6)
    design_plan: List[PagePlan] = Field(min_length=8)
    content_notes: str
    landing_page_copy: LandingCopy
    reels: ReelsPack
    newsletter: NewsletterPack
    funnel: Optional[FunnelPack] = None
    launch_plan_7d: List[Dict[str, Any]] = Field(min_length=7, max_length=7)
    scoring_recalc: BlueprintScore

# ---------------------------
# DB helpers
# ---------------------------
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            password_hash BLOB NOT NULL,
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS brands(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            core_message TEXT NOT NULL,
            audience TEXT NOT NULL,
            tone TEXT NOT NULL,
            themes_json TEXT NOT NULL,
            no_gos_json TEXT NOT NULL,
            canva_template_url TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            brand_id INTEGER NOT NULL,
            price_tier TEXT NOT NULL,
            price_value REAL NOT NULL,
            format_choice TEXT NOT NULL,
            funnel_enabled INTEGER NOT NULL,
            input_json TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(brand_id) REFERENCES brands(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS ideas(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            idea_json TEXT NOT NULL,
            vitality_score INTEGER NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(run_id) REFERENCES runs(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS blueprints(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idea_id INTEGER NOT NULL,
            blueprint_json TEXT NOT NULL,
            blueprint_md TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(idea_id) REFERENCES ideas(id)
        )
    """)

    conn.commit()
    conn.close()

# ---------------------------
# Auth helpers
# ---------------------------
def hash_password(pw: str) -> bytes:
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt(rounds=12))

def check_password(pw: str, pw_hash: bytes) -> bool:
    try:
        return bcrypt.checkpw(pw.encode("utf-8"), pw_hash)
    except Exception:
        return False

def create_user(email: str, password: str) -> Tuple[bool, str]:
    conn = db()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO users(email, password_hash) VALUES (?, ?)",
            (email.lower().strip(), hash_password(password))
        )
        conn.commit()
        return True, "User erstellt."
    except sqlite3.IntegrityError:
        return False, "E-Mail existiert bereits."
    finally:
        conn.close()

def login_user(email: str, password: str) -> Tuple[bool, Optional[int], str]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT id, password_hash FROM users WHERE email = ?", (email.lower().strip(),))
    row = cur.fetchone()
    conn.close()
    if not row:
        return False, None, "Login fehlgeschlagen."
    if check_password(password, row["password_hash"]):
        return True, row["id"], "OK"
    return False, None, "Login fehlgeschlagen."

def session_token(user_id: int) -> str:
    raw = f"{user_id}:{APP_SECRET}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

# ---------------------------
# Brand CRUD
# ---------------------------
def list_brands(user_id: int) -> List[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM brands WHERE user_id = ? ORDER BY created_at DESC", (user_id,))
    rows = cur.fetchall()
    conn.close()
    return rows

def upsert_brand(user_id: int, brand_id: Optional[int], data: Dict[str, Any]) -> int:
    conn = db()
    cur = conn.cursor()
    if brand_id is None:
        cur.execute("""
            INSERT INTO brands(user_id, name, core_message, audience, tone, themes_json, no_gos_json, canva_template_url)
            VALUES(?,?,?,?,?,?,?,?)
        """, (
            user_id,
            data["name"],
            data["core_message"],
            data["audience"],
            data["tone"],
            json.dumps(data["themes"], ensure_ascii=False),
            json.dumps(data["no_gos"], ensure_ascii=False),
            data.get("canva_template_url", "")
        ))
        conn.commit()
        new_id = cur.lastrowid
        conn.close()
        return int(new_id)
    else:
        cur.execute("""
            UPDATE brands
            SET name=?, core_message=?, audience=?, tone=?, themes_json=?, no_gos_json=?, canva_template_url=?
            WHERE id=? AND user_id=?
        """, (
            data["name"],
            data["core_message"],
            data["audience"],
            data["tone"],
            json.dumps(data["themes"], ensure_ascii=False),
            json.dumps(data["no_gos"], ensure_ascii=False),
            data.get("canva_template_url", ""),
            brand_id,
            user_id
        ))
        conn.commit()
        conn.close()
        return int(brand_id)

def get_brand(user_id: int, brand_id: int) -> Optional[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM brands WHERE id=? AND user_id=?", (brand_id, user_id))
    row = cur.fetchone()
    conn.close()
    return row

# ---------------------------
# Runs / Ideas / Blueprints
# ---------------------------
def create_run(
    user_id: int,
    brand_id: int,
    price_tier: str,
    price_value: float,
    format_choice: str,
    funnel_enabled: bool,
    input_json: Dict[str, Any],
) -> int:
    conn = db()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO runs(user_id, brand_id, price_tier, price_value, format_choice, funnel_enabled, input_json)
        VALUES (?,?,?,?,?,?,?)
    """, (
        user_id, brand_id, price_tier, float(price_value), format_choice,
        1 if funnel_enabled else 0,
        json.dumps(input_json, ensure_ascii=False)
    ))
    conn.commit()
    run_id = cur.lastrowid
    conn.close()
    return int(run_id)

def save_ideas(run_id: int, ideas: List[ProductIdea]) -> List[int]:
    conn = db()
    cur = conn.cursor()
    ids: List[int] = []
    for idea in ideas:
        cur.execute(
            "INSERT INTO ideas(run_id, idea_json, vitality_score) VALUES (?,?,?)",
            (run_id, idea.model_dump_json(), int(idea.vitality_score))
        )
        ids.append(int(cur.lastrowid))
    conn.commit()
    conn.close()
    return ids

def save_blueprint(idea_id: int, blueprint: ProductBlueprint, md: str) -> int:
    conn = db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO blueprints(idea_id, blueprint_json, blueprint_md) VALUES (?,?,?)",
        (idea_id, blueprint.model_dump_json(), md)
    )
    conn.commit()
    bid = cur.lastrowid
    conn.close()
    return int(bid)

def list_runs(user_id: int, brand_id: int) -> List[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("""
        SELECT * FROM runs WHERE user_id=? AND brand_id=? ORDER BY created_at DESC
    """, (user_id, brand_id))
    rows = cur.fetchall()
    conn.close()
    return rows

def list_ideas_for_run(run_id: int) -> List[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM ideas WHERE run_id=? ORDER BY vitality_score DESC", (run_id,))
    rows = cur.fetchall()
    conn.close()
    return rows

def get_idea(idea_id: int) -> Optional[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM ideas WHERE id=?", (idea_id,))
    row = cur.fetchone()
    conn.close()
    return row

def get_blueprint_for_idea(idea_id: int) -> Optional[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM blueprints WHERE idea_id=? ORDER BY created_at DESC LIMIT 1", (idea_id,))
    row = cur.fetchone()
    conn.close()
    return row

def get_run_funnel_flag(run_id: int) -> bool:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT funnel_enabled FROM runs WHERE id=?", (run_id,))
    r = cur.fetchone()
    conn.close()
    return bool(r["funnel_enabled"]) if r else False

# ---------------------------
# LLM helpers
# ---------------------------
@dataclass
class LLMConfig:
    model: str = "gpt-4.1-mini"
    temperature: float = 0.7
    max_retries: int = 2

def openai_client() -> OpenAI:
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY fehlt. Setze ihn als ENV oder in Streamlit Secrets.")
    return OpenAI(api_key=OPENAI_API_KEY)

def _extract_json(text: str) -> Any:
    """
    Robust JSON extraction:
    1) Prefer fenced ```json ... ``` block
    2) Fallback: first balanced {...} or [...] (string-safe)
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("LLM Output ist leer oder kein String.")

    # 1) ```json ... ```
    m = re.search(r"```json\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        candidate = m.group(1).strip()
        return json.loads(candidate)

    # 2) Balanced scan for first JSON object/array
    start_obj = text.find("{")
    start_arr = text.find("[")
    if start_obj == -1 and start_arr == -1:
        raise ValueError("Kein JSON-Start gefunden.")

    start = min([x for x in [start_obj, start_arr] if x != -1])
    opening = text[start]
    closing = "}" if opening == "{" else "]"

    depth = 0
    in_str = False
    esc = False

    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == opening:
                depth += 1
            elif ch == closing:
                depth -= 1
                if depth == 0:
                    candidate = text[start:i + 1].strip()
                    return json.loads(candidate)

    raise ValueError("JSON nicht sauber geschlossen (unbalanced braces/brackets).")

def _call_llm_json(prompt: str, cfg: LLMConfig) -> Any:
    client = openai_client()
    last_err: Optional[Exception] = None

    for attempt in range(cfg.max_retries + 1):
        try:
            resp = client.responses.create(
                model=cfg.model,
                input=prompt,
                temperature=cfg.temperature,
            )
            text = getattr(resp, "output_text", None)
            if not text:
                # Fallback: try to stringify the response if output_text not present
                text = str(resp)
            return _extract_json(text)
        except Exception as e:
            last_err = e
            time.sleep(0.6 * (attempt + 1))

    raise RuntimeError(f"LLM JSON Parsing fehlgeschlagen: {last_err}")

# ---------------------------
# Prompt builders (with enforced ```json``` output)
# ---------------------------
def build_ideas_prompt(
    brand: sqlite3.Row,
    tier_key: str,
    price_value: float,
    format_choice: str,
    funnel_enabled: bool
) -> str:
    themes = json.loads(brand["themes_json"])
    no_gos = json.loads(brand["no_gos_json"])
    tier = PRICE_TIERS[tier_key]["tier"]
    allowed_formats = PRICE_TIERS[tier_key]["formats"]

    funnel_instruction = (
        "Funnel ist AKTIV: liefere 'funnel_fit' als konkrete Funnel-Notiz (Entry/Tripwire/Core/Upsell) in einem Satz."
        if funnel_enabled else
        "Funnel ist AUS: liefere 'funnel_fit' als knappe Begründung, warum kein Funnel nötig ist."
    )

    return f"""
Du bist Product-Strategist für digitale Produkte (Deutsch).
WICHTIG: Antworte AUSSCHLIESSLICH mit einem gültigen JSON-Codeblock im Format:

```json
{{ ... }}
