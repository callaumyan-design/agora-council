"""Pydantic schemas for Agora Council deliberation protocols, providers, and sessions."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class DeliberationMode(str, Enum):
    """Supported multi-AI deliberation protocols."""

    DEEP_DEBATE = "deep_debate"      # 5-phase: Propose -> Blind Critique -> Multi-Round Rebuttal -> Borda Vote -> Synthesis
    FAST_COUNCIL = "fast_council"    # 3-phase: Propose -> Blind Critique & Borda Rank -> Synthesis
    RED_BLUE = "red_blue"            # 4-phase: Adversarial Blue/Red/Auditor/Risk -> Cross-Fire Rebuttal -> Stress Vote -> Verdict


class SeatConfig(BaseModel):
    """A single participating AI council seat."""

    seat_id: str = Field(..., description="Unique identifier within session, e.g. seat_1")
    display_name: str = Field(..., description="Human-friendly model/seat label")
    provider: str = Field(..., description="Provider key, e.g. openai, anthropic, gemini, deepseek, openrouter, demo")
    model: str = Field(..., description="Model ID sent to provider API")
    stance_id: str = Field(default="first_principles", description="Cognitive stance / thinking lens ID")
    stance_name: str = Field(default="第一性原理架构师", description="Display name of cognitive lens")
    stance_prompt: str = Field(default="", description="Specific cognitive lens instructions")
    role_reason: str = Field(default="", description="Why this AI was assigned this responsibility")
    temperature: float = Field(default=0.6, ge=0.0, le=1.5)


class DeliberationRequest(BaseModel):
    """Payload to start a new multi-AI deliberation session."""

    question: str = Field(..., min_length=2, max_length=12000, description="Core decision problem or judgment question")
    context: str = Field(default="", max_length=20000, description="Optional constraints, background facts, budget, risk appetite")
    mode: DeliberationMode = Field(default=DeliberationMode.DEEP_DEBATE)
    rebuttal_rounds: int = Field(default=2, ge=1, le=3, description="Number of adversarial rebuttal rounds in deep_debate/red_blue")
    auto_assign_roles: bool = Field(default=False, description="Automatically assign complementary roles to each participating AI")
    seats: Optional[List[SeatConfig]] = Field(default=None, description="Custom council seats; uses saved/default lineup if omitted")
    arbiter_provider: Optional[str] = Field(default=None)
    arbiter_model: Optional[str] = Field(default=None)
    parent_session_id: Optional[str] = Field(default=None, description="Optional previous session ID for follow-up constraint injection")


class FollowUpRequest(BaseModel):
    """Inject a new human constraint or follow-up challenge into an existing decision session."""

    constraint: str = Field(..., min_length=2, max_length=8000)
    mode: DeliberationMode = Field(default=DeliberationMode.FAST_COUNCIL)
    rebuttal_rounds: int = Field(default=1, ge=1, le=3)


class CriteriaScores(BaseModel):
    """4-dimensional peer evaluation scores (1-10 scale)."""

    logic: float = Field(default=7.5, ge=1.0, le=10.0, description="逻辑严密性")
    feasibility: float = Field(default=7.5, ge=1.0, le=10.0, description="落地可行性")
    risk_control: float = Field(default=7.5, ge=1.0, le=10.0, description="风险覆盖度")
    insight: float = Field(default=7.5, ge=1.0, le=10.0, description="洞察与创新性")

    @property
    def weighted_total(self) -> float:
        return round(
            self.logic * 0.30
            + self.feasibility * 0.30
            + self.risk_control * 0.25
            + self.insight * 0.15,
            2,
        )


class PeerTargetCritique(BaseModel):
    """Critique of a single anonymized proposal by one peer reviewer."""

    target_alias: str
    scores: CriteriaScores
    merit: str = Field(default="", description="Steelman strength worth preserving")
    flaw: str = Field(default="", description="Sharpest logical flaw, blind spot, or hidden assumption")


class PeerReviewRecord(BaseModel):
    """Complete blind review emitted by one AI seat in Phase 2."""

    reviewer_seat_id: str
    reviewer_name: str
    reviewer_model: str
    critiques: List[PeerTargetCritique] = Field(default_factory=list)
    ranking: List[str] = Field(default_factory=list, description="Ordered list of aliases best-to-worst, e.g. ['Alpha', 'Gamma', 'Beta']")
    raw_content: str = Field(default="")
    latency_ms: int = 0
    tokens: int = 0


class RebuttalTurn(BaseModel):
    """One seat's response in a Phase 3 adversarial rebuttal round."""

    round_num: int
    seat_id: str
    seat_name: str
    model: str
    alias: str
    stance_action: Literal["DEFEND", "INTEGRATE", "PIVOT"] = "INTEGRATE"
    key_rebuttal: str = ""
    concessions: str = ""
    refined_proposal: str = ""
    confidence: int = Field(default=80, ge=0, le=100)
    raw_content: str = ""
    latency_ms: int = 0
    tokens: int = 0


class FinalVoteRecord(BaseModel):
    """One seat's final post-debate vote in Phase 4."""

    voter_seat_id: str
    voter_name: str
    voter_model: str
    ranking: List[str] = Field(default_factory=list, description="Ordered aliases best-to-worst")
    scores_by_alias: Dict[str, CriteriaScores] = Field(default_factory=dict)
    endorsed_alias: str = ""
    rationale: str = ""
    caveat: str = ""
    latency_ms: int = 0
    tokens: int = 0


class ProviderKeyUpdate(BaseModel):
    """Update API credentials, subscription CLI paths, enabled models, and custom endpoints."""

    keys: Dict[str, str] = Field(default_factory=dict, description="Provider ID -> API key (empty string clears)")
    cli_paths: Optional[Dict[str, str]] = Field(default=None, description="Custom executable paths for chatgpt_sub, claude_sub, antigravity_sub")
    enabled_models: Optional[Dict[str, List[str]]] = Field(default=None, description="Provider ID -> list of user-activated model IDs")
    fetched_models: Optional[Dict[str, List[str]]] = Field(default=None, description="Provider ID -> cached list of discovered model IDs")
    model_labels: Optional[Dict[str, str]] = Field(default=None, description="Model ID -> human-readable display name")
    custom_base_url: Optional[str] = None
    custom_model_hint: Optional[str] = None
    ollama_base_url: Optional[str] = None
    ollama_enabled: Optional[bool] = None
    force_demo_mode: Optional[bool] = None
    default_seats: Optional[List[SeatConfig]] = None
    arbiter_provider: Optional[str] = None
    arbiter_model: Optional[str] = None


class ProviderTestRequest(BaseModel):
    """Test connectivity to a specific provider + model."""

    provider: str
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None


class ProviderModelsRequest(BaseModel):
    """Fetch live model catalog from a provider's API, local Ollama, or local subscription CLI."""

    provider: str
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    binary_path: Optional[str] = None


class SubscriptionTestRequest(BaseModel):
    """Test an official local subscription CLI (or remote bridge worker)."""

    sub_id: Literal["chatgpt_sub", "claude_sub", "antigravity_sub"]
    binary_path: Optional[str] = None
    model: Optional[str] = None


class RelaySubmitRequest(BaseModel):
    """Submit user-pasted response from ChatGPT / Claude / Antigravity desktop or web window."""

    content: str = ""
    use_demo_fallback: bool = False


class BridgeHeartbeatRequest(BaseModel):
    worker_id: str
    hostname: str = "local-pc"
    capabilities: Dict[str, Any] = Field(default_factory=dict)


class BridgeChunkRequest(BaseModel):
    task_id: str
    delta: str


class BridgeCompleteRequest(BaseModel):
    task_id: str
    content: str = ""
    error: Optional[str] = None
