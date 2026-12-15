from dataclasses import dataclass


@dataclass(frozen=True)
class CuratedPreset:
    id: str
    name: str
    description: str
    round_type: str
    target_level: str
    persona: str
    company_style: str
    default_role: str
    topic: str


@dataclass(frozen=True)
class PersonaOption:
    id: str
    label: str
    description: str
    voice_name: str
    style: str


@dataclass(frozen=True)
class CompanyStyleOption:
    id: str
    label: str
    description: str


@dataclass(frozen=True)
class RoundConfig:
    id: str
    label: str
    conciseness_window_sec: int
    rubric_pillars: tuple[str, ...]


@dataclass(frozen=True)
class LengthPresetConfig:
    id: str
    label: str
    question_count: int
    default_warmup: bool


CURATED_PRESETS: tuple[CuratedPreset, ...] = (
    CuratedPreset(
        id="nodejs-backend",
        name="Node.js & Backend Engineering",
        description="Event loop internals, async APIs, Postgres indexing, caching & reliability.",
        round_type="technical",
        target_level="mid",
        persona="skeptical_hiring_manager",
        company_style="none",
        default_role="Backend Engineer",
        topic="Node.js, REST & async APIs, PostgreSQL, caching, queues, and backend reliability",
    ),
    CuratedPreset(
        id="fullstack-react-python",
        name="Full-Stack React & Python",
        description=(
            "React state/rendering, TypeScript contracts, FastAPI async services & DB design."
        ),
        round_type="technical",
        target_level="mid",
        persona="friendly_peer",
        company_style="none",
        default_role="Full-Stack Engineer",
        topic="React, TypeScript, Python/FastAPI, API design, and full-stack architecture",
    ),
    CuratedPreset(
        id="system-design",
        name="System Design & Architecture",
        description=(
            "Distributed architecture, throughput scaling, failure modes & trade-off analysis."
        ),
        round_type="technical",
        target_level="senior",
        persona="bar_raiser",
        company_style="faang_lp",
        default_role="Systems Architect",
        topic="System design, distributed storage, caching, replication, and fault tolerance",
    ),
    CuratedPreset(
        id="faang-behavioral",
        name="FAANG Behavioral (Leadership Principles)",
        description=(
            "Ownership under ambiguity, conflict resolution, deep STAR metrics & reflection."
        ),
        round_type="behavioral",
        target_level="senior",
        persona="bar_raiser",
        company_style="faang_lp",
        default_role="Software Engineer",
        topic="Leadership principles, ownership, disagreement, delivery under pressure & impact",
    ),
    CuratedPreset(
        id="product-case-study",
        name="Product & Strategy Case Study",
        description=(
            "Structured product framing, metric trees, sizing, prioritization & GTM trade-offs."
        ),
        round_type="case_study",
        target_level="mid",
        persona="startup_founder",
        company_style="consulting_case",
        default_role="Product Manager",
        topic="Product strategy, metric decomposition, prioritization & market trade-offs",
    ),
    CuratedPreset(
        id="hr-culture-fit",
        name="HR & Culture Fit Screen",
        description=(
            "Career motivation, team collaboration, feedback habits & concise communication."
        ),
        round_type="hr_culture",
        target_level="junior",
        persona="friendly_peer",
        company_style="none",
        default_role="General Role",
        topic="Role motivation, values alignment, collaboration, conflict & growth mindset",
    ),
)

PRESET_BY_ID: dict[str, CuratedPreset] = {p.id: p for p in CURATED_PRESETS}

PERSONA_OPTIONS: tuple[PersonaOption, ...] = (
    PersonaOption(
        id="friendly_peer",
        label="Friendly Peer",
        description=(
            "Collaborative senior teammate focused on clear thinking and supportive follow-ups."
        ),
        voice_name="Kore",
        style="warm, encouraging",
    ),
    PersonaOption(
        id="skeptical_hiring_manager",
        label="Skeptical Hiring Manager",
        description="Direct lead who probes assumptions, ownership, and production edge cases.",
        voice_name="Charon",
        style="direct, mildly skeptical",
    ),
    PersonaOption(
        id="startup_founder",
        label="Startup Founder",
        description="Crisp, fast-paced builder testing pragmatism, speed, and product instincts.",
        voice_name="Puck",
        style="crisp, fast-paced",
    ),
    PersonaOption(
        id="bar_raiser",
        label="Bar Raiser",
        description="Calm, high-bar evaluator probing depth, scale, and rigorous trade-offs.",
        voice_name="Fenrir",
        style="calm, authoritative",
    ),
)

PERSONA_BY_ID: dict[str, PersonaOption] = {p.id: p for p in PERSONA_OPTIONS}

COMPANY_STYLE_OPTIONS: tuple[CompanyStyleOption, ...] = (
    CompanyStyleOption(
        id="none",
        label="Standard / Neutral",
        description="Balanced industry-standard expectations without a specific company rubric.",
    ),
    CompanyStyleOption(
        id="faang_lp",
        label="FAANG / Leadership Principles",
        description="High bar for scale, quantifiable impact, ownership, and structured depth.",
    ),
    CompanyStyleOption(
        id="scrappy_startup",
        label="Scrappy Startup",
        description="Prioritizes shipping velocity, resourcefulness, and end-to-end ownership.",
    ),
    CompanyStyleOption(
        id="consulting_case",
        label="Consulting Case",
        description="MECE structuring, quantitative estimation, and crisp executive synthesis.",
    ),
    CompanyStyleOption(
        id="enterprise",
        label="Enterprise",
        description="Reliability, governance, cross-team alignment, and operational maturity.",
    ),
)

ROUND_CONFIGS: dict[str, RoundConfig] = {
    "behavioral": RoundConfig(
        id="behavioral",
        label="Behavioral",
        conciseness_window_sec=120,
        rubric_pillars=(
            "Situation Clarity",
            "Ownership & Action",
            "Measurable Impact",
            "Structure (STAR)",
            "Self-Awareness",
        ),
    ),
    "technical": RoundConfig(
        id="technical",
        label="Technical",
        conciseness_window_sec=120,
        rubric_pillars=(
            "Technical Accuracy",
            "Architectural Depth",
            "Trade-off Analysis",
            "Edge Cases & Reliability",
            "Communication Clarity",
        ),
    ),
    "case_study": RoundConfig(
        id="case_study",
        label="Case Study",
        conciseness_window_sec=150,
        rubric_pillars=(
            "Problem Framing",
            "Structured Breakdown",
            "Quantitative Reasoning",
            "Business Judgment",
            "Synthesis",
        ),
    ),
    "hr_culture": RoundConfig(
        id="hr_culture",
        label="HR & Culture",
        conciseness_window_sec=75,
        rubric_pillars=(
            "Role Motivation",
            "Culture & Values Alignment",
            "Collaboration & Conflict",
            "Growth Mindset",
            "Conciseness",
        ),
    ),
}

LENGTH_PRESETS: dict[str, LengthPresetConfig] = {
    "sprint_10m": LengthPresetConfig(
        id="sprint_10m",
        label="10m Sprint",
        question_count=3,
        default_warmup=False,
    ),
    "standard_30m": LengthPresetConfig(
        id="standard_30m",
        label="30m Standard",
        question_count=6,
        default_warmup=True,
    ),
    "full_45m": LengthPresetConfig(
        id="full_45m",
        label="45m Full",
        question_count=9,
        default_warmup=True,
    ),
}

CANDIDATE_LEVELS: tuple[str, ...] = (
    "fresher",
    "junior",
    "mid",
    "senior",
    "lead",
    "career_switcher",
)

TARGET_LEVELS: tuple[str, ...] = (
    "intern",
    "junior",
    "mid",
    "senior",
    "lead",
)

CANDIDATE_LEVEL_RANK: dict[str, int] = {
    "fresher": 1,
    "career_switcher": 1,
    "junior": 2,
    "mid": 3,
    "senior": 4,
    "lead": 5,
}

TARGET_LEVEL_RANK: dict[str, int] = {
    "intern": 1,
    "junior": 2,
    "mid": 3,
    "senior": 4,
    "lead": 5,
}


def is_stretch_role(candidate_level: str, target_level: str) -> bool:
    return CANDIDATE_LEVEL_RANK[candidate_level] < TARGET_LEVEL_RANK[target_level]


def default_warmup_for_length(length_preset: str | None) -> bool:
    if length_preset is None:
        return False
    cfg = LENGTH_PRESETS.get(length_preset)
    return cfg.default_warmup if cfg is not None else True
