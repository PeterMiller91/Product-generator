import os
import json
import time
import sqlite3
import hashlib
from dataclasses import dataclass
from typing import List, Optional, Literal, Dict, Any, Tuple

import streamlit as st
from pydantic import BaseModel, Field, ValidationError

# Password hashing
import bcrypt

# OpenAI (openai>=1.0.0)
from openai import OpenAI

# Optional Notion
try:
    from notion_client import Client as NotionClient
except Exception:
    NotionClient = None

# ---------------------------
# Config
# ---------------------------
APP_TITLE = "Digital Product Builder (MVP)"
DB_PATH = os.getenv("DB_PATH", "app.db")
APP_SECRET = os.getenv("APP_SECRET", "change-me")  # used for session token salting

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
NOTION_TOKEN = os.getenv("NOTION_TOKEN", "")
NOTION_DATABASE_ID = os.getenv("NOTION_DATABASE_ID", "")

# ---------------------------
# Price & Formats
# ---------------------------
PRICE_TIERS = {
    "Low (9,99–39)": {"tier": "low", "prices": [9.99, 19, 29, 39],
                      "formats": ["Onepager", "Checklist", "PDF-Guide", "Mini-Template"]},
    "Mid (49–299)": {"tier": "mid", "prices": [49, 79, 99, 149, 199, 299],
                     "formats": ["Workbook", "Mini-Kurs", "E-Mail-Kurs", "Notion-System"]},
    "High (499–999)": {"tier": "high", "prices": [499, 799, 999],
                       "formats": ["Coaching-Paket", "Mentoring", "Großer Videokurs"]},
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
        cur.execute("INSERT INTO users(email, password_hash) VALUES (?, ?)", (email.lower().strip(), hash_password(password)))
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
def create_run(user_id: int, brand_id: int, price_tier: str, price_value: float, format_choice: str,
               funnel_enabled: bool, input_json: Dict[str, Any]) -> int:
    conn = db()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO runs(user_id, brand_id, price_tier, price_value, format_choice, funnel_enabled, input_json)
        VALUES (?,?,?,?,?,?,?)
    """, (
        user_id, brand_id, price_tier, price_value, format_choice,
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
    ids = []
    for idea in ideas:
        cur.execute("""
            INSERT INTO ideas(run_id, idea_json, vitality_score) VALUES (?,?,?)
        """, (run_id, idea.model_dump_json(), int(idea.vitality_score)))
        ids.append(int(cur.lastrowid))
    conn.commit()
    conn.close()
    return ids

def save_blueprint(idea_id: int, blueprint: ProductBlueprint, md: str) -> int:
    conn = db()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO blueprints(idea_id, blueprint_json, blueprint_md) VALUES (?,?,?)
    """, (idea_id, blueprint.model_dump_json(), md))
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

# ---------------------------
# LLM helpers
# ---------------------------
@dataclass
class LLMConfig:
    model: str = "gpt-4.1-mini"  # replace with your preferred model
    temperature: float = 0.7
    max_retries: int = 2

def openai_client() -> OpenAI:
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY fehlt. Setze ihn als ENV oder in Streamlit Secrets.")
    return OpenAI(api_key=OPENAI_API_KEY)

def _call_llm_json(prompt: str, cfg: LLMConfig) -> Any:
    client = openai_client()
    last_err = None
    for attempt in range(cfg.max_retries + 1):
        try:
            resp = client.responses.create(
                model=cfg.model,
                input=prompt,
                temperature=cfg.temperature,
            )
            text = resp.output_text
            # Try to locate JSON
            start = text.find("{")
            start_list = text.find("[")
            if start_list != -1 and (start == -1 or start_list < start):
                start = start_list
            if start == -1:
                raise ValueError("Kein JSON gefunden.")
            json_str = text[start:].strip()
            return json.loads(json_str)
        except Exception as e:
            last_err = e
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"LLM JSON Parsing fehlgeschlagen: {last_err}")

def build_ideas_prompt(brand: sqlite3.Row, tier_key: str, price_value: float, format_choice: str,
                       funnel_enabled: bool) -> str:
    themes = json.loads(brand["themes_json"])
    no_gos = json.loads(brand["no_gos_json"])
    tier = PRICE_TIERS[tier_key]["tier"]
    allowed_formats = PRICE_TIERS[tier_key]["formats"]
    funnel_instruction = "Erzeuge zusätzlich Funnel-Fit und konkrete Funnel-Notizen." if funnel_enabled else "Funnel ist deaktiviert; gib nur eine knappe Aussage, warum Funnel nicht nötig ist."

    return f"""
Du bist Product-Strategist für digitale Produkte (Deutsch). Output AUSSCHLIESSLICH gültiges JSON (keine Markdown, keine Erklärtexte).
Erzeuge exakt 10 Produktideen, abgestimmt auf Brand und die Constraints.

Brand:
- Name: {brand["name"]}
- Kernbotschaft: {brand["core_message"]}
- Zielgruppe: {brand["audience"]}
- Tonalität: {brand["tone"]}
- Themencluster: {themes}
- No-Go's: {no_gos}
Kanäle: Reels + Newsletter

Constraints:
- price_tier: "{tier}"
- price: {price_value}
- format_choice: "{format_choice}"
- allowed_formats: {allowed_formats}
- {funnel_instruction}

Scoring (0–5 je Kategorie) + Begründung:
market_pull, monetization, feasibility, differentiation, funnel_fit, distribution_fit
Gewichte: 25/20/20/15/10/10 => vitality_score 0–100.
Zusätzlich: confidence 0–100 und red_flags Liste.

JSON Schema:
{{
  "ideas": [
    {{
      "product_name": "...",
      "price": {price_value},
      "price_tier": "{tier}",
      "format": "{format_choice}",
      "promise": "...",
      "target_segment": "...",
      "core_problem": "...",
      "unique_mechanism": "...",
      "deliverables": ["..."],
      "time_to_build_hours": 0.0,
      "funnel_fit": "...",
      "reels_hooks": ["hook1", "... (10 total)"],
      "newsletter_angle": "...",
      "score_breakdown": {{
        "market_pull": 0,
        "monetization": 0,
        "feasibility": 0,
        "differentiation": 0,
        "funnel_fit": 0,
        "distribution_fit": 0,
        "reasoning": "..."
      }},
      "vitality_score": 0,
      "confidence": 0,
      "red_flags": ["..."]
    }}
  ]
}}

Regeln:
- Keine Duplikate/near-duplicates.
- unique_mechanism muss konkret sein (kein generisches Mindset-Blabla).
- time_to_build_hours plausibel für {tier} + {format_choice}.
- reels_hooks exakt 10, newsletter subject angle muss klickstark sein.
""".strip()

def build_blueprint_prompt(brand: sqlite3.Row, idea: ProductIdea, funnel_enabled: bool) -> str:
    themes = json.loads(brand["themes_json"])
    no_gos = json.loads(brand["no_gos_json"])

    funnel_schema = """
"funnel": {
  "entry":"...",
  "tripwire":"...",
  "core":"...",
  "upsell":"...",
  "kpis":["..."]
},
""" if funnel_enabled else """"funnel": null,"""

    funnel_rule = "Funnel ist AKTIV: liefere funnel Pack." if funnel_enabled else "Funnel ist AUS: setze funnel = null."

    return f"""
Du bist Product-Builder (Deutsch). Output AUSSCHLIESSLICH gültiges JSON.
Baue einen vollständigen Produkt-Blueprint für die ausgewählte Idee.

Brand:
- Name: {brand["name"]}
- Kernbotschaft: {brand["core_message"]}
- Zielgruppe: {brand["audience"]}
- Tonalität: {brand["tone"]}
- Themencluster: {themes}
- No-Go's: {no_gos}
Kanäle: Reels + Newsletter

Ausgewählte Idee (verbindlich):
{idea.model_dump_json()}

{funnel_rule}

JSON Schema:
{{
  "title_variants": ["... (5)"],
  "product_structure": [
    {{"title":"...", "outcome":"...", "bullets":["...","...","..."]}}
  ],
  "design_plan": [
    {{"page":1, "headline":"...", "bullets":["...","..."]}}
  ],
  "content_notes": "...",
  "landing_page_copy": {{
    "hero":"...",
    "benefits":["... (min 5)"],
    "bullets":["... (min 7)"],
    "objections":["... (min 5)"],
    "faq":["... (min 5)"],
    "cta":"..."
  }},
  "reels": {{
    "hooks":["... (min 10)"],
    "script_outline":["... (min 7)"],
    "captions":["... (min 5)"]
  }},
  "newsletter": {{
    "subject_lines":["... (min 8)"],
    "outline":["... (min 7)"],
    "full_draft":"..."
  }},
  {funnel_schema}
  "launch_plan_7d":[
    {{"day":1, "actions":["..."]}},
    {{"day":2, "actions":["..."]}},
    {{"day":3, "actions":["..."]}},
    {{"day":4, "actions":["..."]}},
    {{"day":5, "actions":["..."]}},
    {{"day":6, "actions":["..."]}},
    {{"day":7, "actions":["..."]}}
  ],
  "scoring_recalc": {{
    "score_breakdown": {{
      "market_pull":0,"monetization":0,"feasibility":0,"differentiation":0,"funnel_fit":0,"distribution_fit":0,
      "reasoning":"..."
    }},
    "vitality_score":0,
    "confidence":0,
    "red_flags":["..."]
  }}
}}

Regeln:
- product_structure min 6 Module bei Mid/High, min 6 Kapitel/Abschnitte bei Low (als Module zählen).
- design_plan min 8 Seiten (Low) / min 12 Seiten (Mid) / min 16 Seiten (High Kurs/Coaching-Unterlagen).
- Landing Copy muss zur Tonalität passen.
- Newsletter full_draft: vollständig, sendefähig.
""".strip()

def blueprint_to_markdown(brand: sqlite3.Row, idea: ProductIdea, bp: ProductBlueprint) -> str:
    canva_url = brand["canva_template_url"] or ""
    parts = []
    parts.append(f"# {idea.product_name}\n")
    parts.append(f"**Preis:** {idea.price} EUR  \n**Format:** {idea.format}  \n**Vitalitätsscore:** {bp.scoring_recalc.vitality_score}/100 (Confidence {bp.scoring_recalc.confidence})\n")

    if canva_url.strip():
        parts.append(f"**Canva Template:** {canva_url}\n")

    parts.append("## Titelvarianten\n" + "\n".join([f"- {t}" for t in bp.title_variants]) + "\n")

    parts.append("## Produktstruktur\n" + "\n".join(
        [f"### {i+1}. {m.title}\n**Outcome:** {m.outcome}\n" + "\n".join([f"- {b}" for b in m.bullets]) for i, m in enumerate(bp.product_structure)]
    ) + "\n")

    parts.append("## Canva-Seitenplan\n" + "\n".join(
        [f"- **Seite {p.page}:** {p.headline} — " + "; ".join(p.bullets) for p in bp.design_plan]
    ) + "\n")

    lp = bp.landing_page_copy
    parts.append("## Landing Page Copy\n"
                 f"**Hero:** {lp.hero}\n\n"
                 f"**Benefits:**\n" + "\n".join([f"- {x}" for x in lp.benefits]) + "\n\n"
                 f"**Bullets:**\n" + "\n".join([f"- {x}" for x in lp.bullets]) + "\n\n"
                 f"**Objections:**\n" + "\n".join([f"- {x}" for x in lp.objections]) + "\n\n"
                 f"**FAQ:**\n" + "\n".join([f"- {x}" for x in lp.faq]) + "\n\n"
                 f"**CTA:** {lp.cta}\n")

    parts.append("## Reels Paket\n"
                 "**Hooks:**\n" + "\n".join([f"- {h}" for h in bp.reels.hooks]) + "\n\n"
                 "**Script Outline:**\n" + "\n".join([f"- {s}" for s in bp.reels.script_outline]) + "\n\n"
                 "**Captions:**\n" + "\n".join([f"- {c}" for c in bp.reels.captions]) + "\n")

    parts.append("## Newsletter\n"
                 "**Subject Lines:**\n" + "\n".join([f"- {s}" for s in bp.newsletter.subject_lines]) + "\n\n"
                 "**Outline:**\n" + "\n".join([f"- {o}" for o in bp.newsletter.outline]) + "\n\n"
                 "**Full Draft:**\n\n" + bp.newsletter.full_draft + "\n")

    if bp.funnel:
        parts.append("## Funnel\n"
                     f"- **Entry:** {bp.funnel.entry}\n"
                     f"- **Tripwire:** {bp.funnel.tripwire}\n"
                     f"- **Core:** {bp.funnel.core}\n"
                     f"- **Upsell:** {bp.funnel.upsell}\n"
                     f"- **KPIs:**\n" + "\n".join([f"  - {k}" for k in bp.funnel.kpis]) + "\n")

    parts.append("## 7-Tage Launch Plan\n" + "\n".join(
        [f"- **Tag {d['day']}**: " + " | ".join(d.get("actions", [])) for d in bp.launch_plan_7d]
    ) + "\n")

    sb = bp.scoring_recalc.score_breakdown
    parts.append("## Score Begründung\n"
                 f"- Market Pull: {sb.market_pull}/5\n"
                 f"- Monetarisierung: {sb.monetization}/5\n"
                 f"- Umsetzbarkeit: {sb.feasibility}/5\n"
                 f"- Differenzierung: {sb.differentiation}/5\n"
                 f"- Funnel-Fit: {sb.funnel_fit}/5\n"
                 f"- Distribution-Fit: {sb.distribution_fit}/5\n\n"
                 f"**Reasoning:** {sb.reasoning}\n")

    if bp.scoring_recalc.red_flags:
        parts.append("## Red Flags\n" + "\n".join([f"- {x}" for x in bp.scoring_recalc.red_flags]) + "\n")

    return "\n".join(parts)

# ---------------------------
# Notion helpers (optional)
# ---------------------------
def notion_ready() -> bool:
    return bool(NOTION_TOKEN) and NotionClient is not None

def notion_client():
    if not notion_ready():
        raise RuntimeError("Notion nicht konfiguriert.")
    return NotionClient(auth=NOTION_TOKEN)

def render_notion_setup_instructions():
    st.info(
        "Notion Setup (MVP):\n"
        "1) Erstelle in Notion eine Datenbank (Table) namens z.B. 'Product Blueprints'.\n"
        "2) Spalten: Name (Title), Price (Number), Format (Select), Score (Number), Created (Date), Content (Rich Text).\n"
        "3) Teile die DB mit deiner Notion Integration.\n"
        "4) Trage NOTION_TOKEN und NOTION_DATABASE_ID in Secrets/ENV ein.\n"
    )

def export_to_notion_page(title: str, properties: Dict[str, Any], content_md: str) -> str:
    if not (notion_ready() and NOTION_DATABASE_ID):
        raise RuntimeError("NOTION_DATABASE_ID fehlt oder Notion nicht ready.")
    nc = notion_client()
    # Minimal: create page with a rich text content block
    page = nc.pages.create(
        parent={"database_id": NOTION_DATABASE_ID},
        properties=properties,
        children=[
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {"rich_text": [{"type": "text", "text": {"content": content_md[:1800]}}]}
            }
        ]
    )
    return page.get("id", "")

# ---------------------------
# Streamlit UI
# ---------------------------
def ensure_state():
    st.session_state.setdefault("authed", False)
    st.session_state.setdefault("user_id", None)
    st.session_state.setdefault("brand_id", None)
    st.session_state.setdefault("current_run_id", None)
    st.session_state.setdefault("current_idea_id", None)
    st.session_state.setdefault("last_ideas", [])
    st.session_state.setdefault("last_blueprint_md", "")
    st.session_state.setdefault("last_blueprint_json", "")

def login_screen():
    st.title(APP_TITLE)
    st.subheader("Login")

    col1, col2 = st.columns(2)
    with col1:
        email = st.text_input("E-Mail", key="login_email")
        pw = st.text_input("Passwort", type="password", key="login_pw")
        if st.button("Login"):
            ok, uid, msg = login_user(email, pw)
            if ok:
                st.session_state.authed = True
                st.session_state.user_id = uid
                st.session_state.token = session_token(uid)
                st.success("Eingeloggt.")
                st.rerun()
            else:
                st.error(msg)

    with col2:
        st.caption("Register (optional)")
        r_email = st.text_input("Neue E-Mail", key="reg_email")
        r_pw = st.text_input("Neues Passwort", type="password", key="reg_pw")
        if st.button("User anlegen"):
            if len(r_pw) < 8:
                st.error("Passwort muss mindestens 8 Zeichen haben.")
            else:
                ok, msg = create_user(r_email, r_pw)
                st.success(msg) if ok else st.error(msg)

def brand_editor(user_id: int):
    st.subheader("Brand Setup")
    brands = list_brands(user_id)
    brand_options = {f"{b['name']} (#{b['id']})": b["id"] for b in brands}
    selected_label = st.selectbox("Brand wählen", ["— neu —"] + list(brand_options.keys()))
    selected_id = brand_options.get(selected_label) if selected_label != "— neu —" else None

    existing = get_brand(user_id, selected_id) if selected_id else None

    name = st.text_input("Brand-Name", value=(existing["name"] if existing else ""))
    core_message = st.text_area("Kernbotschaft", value=(existing["core_message"] if existing else ""), height=80)
    audience = st.text_input("Zielgruppe", value=(existing["audience"] if existing else ""))
    tone = st.text_input("Tonalität", value=(existing["tone"] if existing else "direkt, klar, motivierend"))

    themes_default = json.loads(existing["themes_json"]) if existing else ["Thema 1", "Thema 2", "Thema 3"]
    themes = st.text_input("Themencluster (kommagetrennt)", value=", ".join(themes_default))
    no_gos_default = json.loads(existing["no_gos_json"]) if existing else []
    no_gos = st.text_input("No-Go's (kommagetrennt)", value=", ".join(no_gos_default))

    canva_template_url = st.text_input("Canva Template Link (optional)", value=(existing["canva_template_url"] if existing else ""))

    if st.button("Brand speichern"):
        data = {
            "name": name.strip(),
            "core_message": core_message.strip(),
            "audience": audience.strip(),
            "tone": tone.strip(),
            "themes": [x.strip() for x in themes.split(",") if x.strip()],
            "no_gos": [x.strip() for x in no_gos.split(",") if x.strip()],
            "canva_template_url": canva_template_url.strip(),
        }
        if not data["name"] or not data["core_message"] or not data["audience"]:
            st.error("Bitte Brand-Name, Kernbotschaft und Zielgruppe ausfüllen.")
        else:
            bid = upsert_brand(user_id, selected_id, data)
            st.session_state.brand_id = bid
            st.success(f"Gespeichert (Brand #{bid}).")
            st.rerun()

def ideas_tab(user_id: int, brand_id: int):
    brand = get_brand(user_id, brand_id)
    if not brand:
        st.warning("Bitte zuerst eine Brand anlegen/auswählen.")
        return

    st.subheader("Ideen generieren")

    tier_key = st.selectbox("Preisrange", list(PRICE_TIERS.keys()))
    tier = PRICE_TIERS[tier_key]["tier"]
    price_value = st.selectbox("Preis", PRICE_TIERS[tier_key]["prices"])
    format_choice = st.selectbox("Format", PRICE_TIERS[tier_key]["formats"])
    funnel_enabled = st.toggle("Funnel aktivieren", value=False)

    llm_model = st.text_input("LLM Model", value="gpt-4.1-mini")
    temperature = st.slider("Temperature", 0.0, 1.0, 0.7, 0.05)

    if st.button("10 Produktideen generieren"):
        if not OPENAI_API_KEY:
            st.error("OPENAI_API_KEY fehlt.")
            return
        cfg = LLMConfig(model=llm_model, temperature=temperature, max_retries=2)

        input_json = {
            "brand_id": brand_id,
            "price_tier": tier,
            "price_value": price_value,
            "format_choice": format_choice,
            "funnel_enabled": funnel_enabled,
            "channels": ["reels", "newsletter"],
        }
        run_id = create_run(user_id, brand_id, tier, float(price_value), format_choice, funnel_enabled, input_json)
        st.session_state.current_run_id = run_id

        prompt = build_ideas_prompt(brand, tier_key, float(price_value), format_choice, funnel_enabled)
        with st.spinner("LLM generiert Ideen..."):
            raw = _call_llm_json(prompt, cfg)

        try:
            ideas = [ProductIdea(**x) for x in raw["ideas"]]
        except (KeyError, ValidationError) as e:
            st.error("Schema-Validierung fehlgeschlagen. Tipp: Temperature reduzieren.")
            st.code(str(e))
            st.code(json.dumps(raw, ensure_ascii=False, indent=2))
            return

        # Save
        idea_ids = save_ideas(run_id, ideas)
        # Keep in session
        st.session_state.last_ideas = [{"id": idea_ids[i], **ideas[i].model_dump()} for i in range(len(ideas))]

        st.success("Ideen gespeichert.")
        st.rerun()

    # Show latest ideas
    ideas_rows = []
    if st.session_state.current_run_id:
        ideas_rows = list_ideas_for_run(st.session_state.current_run_id)

    if ideas_rows:
        st.markdown("### Ergebnisse")
        for row in ideas_rows:
            idea = ProductIdea.model_validate_json(row["idea_json"])
            with st.expander(f"{idea.vitality_score}/100 — {idea.product_name} ({idea.format}, {idea.price}€)"):
                st.write(idea.promise)
                st.markdown("**Unique Mechanism:** " + idea.unique_mechanism)
                st.markdown("**Reels Hooks (10):**\n" + "\n".join([f"- {h}" for h in idea.reels_hooks]))
                st.markdown("**Newsletter Angle:** " + idea.newsletter_angle)
                st.markdown("**Red Flags:** " + (", ".join(idea.red_flags) if idea.red_flags else "—"))
                if st.button("Blueprint erstellen", key=f"bp_{row['id']}"):
                    st.session_state.current_idea_id = int(row["id"])
                    st.rerun()

def blueprint_tab(user_id: int, brand_id: int):
    brand = get_brand(user_id, brand_id)
    if not brand:
        st.warning("Bitte zuerst eine Brand anlegen/auswählen.")
        return

    st.subheader("Blueprint")
    idea_id = st.session_state.current_idea_id
    if not idea_id:
        st.info("Wähle zuerst in 'Ideen' eine Idee aus und klicke auf 'Blueprint erstellen'.")
        return

    idea_row = get_idea(idea_id)
    if not idea_row:
        st.error("Idee nicht gefunden.")
        return
    idea = ProductIdea.model_validate_json(idea_row["idea_json"])

    # Determine funnel flag from run
    run_id = idea_row["run_id"]
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT funnel_enabled FROM runs WHERE id=?", (run_id,))
    r = cur.fetchone()
    conn.close()
    funnel_enabled = bool(r["funnel_enabled"]) if r else False

    st.markdown(f"### {idea.product_name}")
    st.write(f"Preis: {idea.price}€ | Format: {idea.format} | Vitalität: {idea.vitality_score}/100 (Confidence {idea.confidence})")

    existing_bp = get_blueprint_for_idea(idea_id)
    llm_model = st.text_input("LLM Model (Blueprint)", value="gpt-4.1-mini")
    temperature = st.slider("Temperature (Blueprint)", 0.0, 1.0, 0.6, 0.05)

    if st.button("Blueprint jetzt generieren / neu generieren"):
        if not OPENAI_API_KEY:
            st.error("OPENAI_API_KEY fehlt.")
            return
        cfg = LLMConfig(model=llm_model, temperature=temperature, max_retries=2)
        prompt = build_blueprint_prompt(brand, idea, funnel_enabled)
        with st.spinner("LLM baut Blueprint..."):
            raw = _call_llm_json(prompt, cfg)
        try:
            bp = ProductBlueprint(**raw)
        except ValidationError as e:
            st.error("Blueprint Schema-Validierung fehlgeschlagen. Temperature reduzieren oder erneut versuchen.")
            st.code(str(e))
            st.code(json.dumps(raw, ensure_ascii=False, indent=2))
            return

        md = blueprint_to_markdown(brand, idea, bp)
        save_blueprint(idea_id, bp, md)
        st.session_state.last_blueprint_md = md
        st.session_state.last_blueprint_json = bp.model_dump_json()
        st.success("Blueprint gespeichert.")
        st.rerun()

    # Display existing blueprint
    if existing_bp:
        md = existing_bp["blueprint_md"]
        st.markdown("---")
        st.markdown(md)

        # Downloads
        st.download_button("Markdown herunterladen", data=md.encode("utf-8"), file_name=f"{idea.product_name}_blueprint.md", mime="text/markdown")
        st.download_button("JSON herunterladen", data=existing_bp["blueprint_json"].encode("utf-8"), file_name=f"{idea.product_name}_blueprint.json", mime="application/json")

        # Canva assist
        st.markdown("### Canva Assist")
        if brand["canva_template_url"]:
            st.write("Template-Link ist gesetzt. Öffne dein Template und nutze den Seitenplan im Blueprint.")
        else:
            st.info("Optional: Setze im Brand Setup einen Canva Template Link, dann springst du direkt in dein Template.")

        # Notion
        st.markdown("### Notion Export")
        if not notion_ready():
            render_notion_setup_instructions()
            st.caption("Sobald NOTION_TOKEN + NOTION_DATABASE_ID gesetzt sind, erscheint hier der Export-Button.")
        else:
            if not NOTION_DATABASE_ID:
                render_notion_setup_instructions()
            else:
                if st.button("In Notion exportieren"):
                    try:
                        props = {
                            "Name": {"title": [{"text": {"content": idea.product_name}}]},
                            "Price": {"number": float(idea.price)},
                            "Score": {"number": float(idea.vitality_score)},
                            "Format": {"select": {"name": idea.format}},
                        }
                        pid = export_to_notion_page(idea.product_name, props, md)
                        st.success(f"Notion Page erstellt: {pid}")
                    except Exception as e:
                        st.error(str(e))
    else:
        st.info("Noch kein Blueprint gespeichert. Klicke oben auf 'Blueprint generieren'.")

def history_tab(user_id: int, brand_id: int):
    st.subheader("History")
    runs = list_runs(user_id, brand_id)
    if not runs:
        st.info("Keine Runs vorhanden.")
        return
    for r in runs:
        with st.expander(f"Run #{r['id']} — {r['created_at']} — {r['price_tier']} {r['price_value']}€ — {r['format_choice']} — Funnel={'Ja' if r['funnel_enabled'] else 'Nein'}"):
            ideas = list_ideas_for_run(r["id"])
            st.write(f"Ideen: {len(ideas)}")
            for row in ideas:
                idea = ProductIdea.model_validate_json(row["idea_json"])
                cols = st.columns([6, 2, 2])
                cols[0].write(f"{idea.vitality_score}/100 — {idea.product_name}")
                if cols[1].button("Öffnen", key=f"open_{row['id']}"):
                    st.session_state.current_run_id = int(r["id"])
                    st.session_state.current_idea_id = int(row["id"])
                    st.rerun()
                if cols[2].button("Blueprint", key=f"bpopen_{row['id']}"):
                    st.session_state.current_idea_id = int(row["id"])
                    st.rerun()

def app():
    st.set_page_config(page_title=APP_TITLE, layout="wide")
    init_db()
    ensure_state()

    if not st.session_state.authed:
        login_screen()
        return

    user_id = st.session_state.user_id
    st.title(APP_TITLE)

    # Sidebar
    with st.sidebar:
        st.markdown("## Navigation")
        if st.button("Logout"):
            st.session_state.authed = False
            st.session_state.user_id = None
            st.session_state.brand_id = None
            st.session_state.current_run_id = None
            st.session_state.current_idea_id = None
            st.rerun()

        st.markdown("---")
        st.markdown("## Brand")
        brands = list_brands(user_id)
        if brands:
            opts = {f"{b['name']} (#{b['id']})": b["id"] for b in brands}
            label = st.selectbox("Aktive Brand", list(opts.keys()), index=0)
            st.session_state.brand_id = opts[label]
        else:
            st.session_state.brand_id = None
            st.info("Lege eine Brand an.")

    # Main
    st.markdown("### Setup")
    brand_editor(user_id)

    if not st.session_state.brand_id:
        st.stop()

    tabs = st.tabs(["Ideen", "Blueprint", "History"])
    with tabs[0]:
        ideas_tab(user_id, st.session_state.brand_id)
    with tabs[1]:
        blueprint_tab(user_id, st.session_state.brand_id)
    with tabs[2]:
        history_tab(user_id, st.session_state.brand_id)

if __name__ == "__main__":
    app()