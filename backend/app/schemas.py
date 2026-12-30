"""Pydantic v2 schemas for data validation and API serialization."""

import math
from typing import Annotated, List, Optional, Any, Union, Literal, Dict
from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, ConfigDict, field_validator


# ---------------------------------------------------------------------------
# Shared field types
# ---------------------------------------------------------------------------

# Upper limits keep NaN, infinity and sizes the pricing arithmetic can't round out of the database.
MAX_MONEY = 1_000_000_000_000
MAX_QUANTITY = 1_000_000

BidValue = Annotated[float, Field(ge=-MAX_MONEY, le=MAX_MONEY, allow_inf_nan=False)]


def _check_date_text(v: str) -> str:
    # SQLite turns number-like text in a DATE column into a number, which can't be read back as a date.
    try:
        float(v)
    except ValueError:
        return v
    raise ValueError("Enter a date such as 2026-03-31.")


DateText = Annotated[str, Field(max_length=60), AfterValidator(_check_date_text)]


def _stored_number(v: Any) -> Optional[float]:
    try:
        number = float(v)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# For reading rows saved before input was checked: one bad value must not break a whole list.
StoredNumber = Annotated[Optional[float], BeforeValidator(_stored_number)]
StoredInt = Annotated[Optional[int], BeforeValidator(lambda v: v if isinstance(v, int) else None)]
StoredOrder = Annotated[int, BeforeValidator(lambda v: v if isinstance(v, int) else 0)]
StoredText = Annotated[Optional[str], BeforeValidator(lambda v: None if v is None else str(v))]
StoredStatus = Annotated[str, BeforeValidator(lambda v: v or "draft")]


# ---------------------------------------------------------------------------
# Health Schemas
# ---------------------------------------------------------------------------

class HealthResponse(BaseModel):
    status: str = Field(default="ok", description="Application health status")
    version: str = Field(default="1.0.0", description="Application version")
    database: str = Field(default="connected", description="Database connection status")


# ---------------------------------------------------------------------------
# Settings Schemas
# ---------------------------------------------------------------------------

class SettingsBase(BaseModel):
    classification_provider: Optional[str] = Field(
        default="auto",
        description="LLM provider for classification (auto | gemini | claude | groq | local | mock)"
    )
    classification_model: str = Field(
        default="gemini-3.1-flash-lite-preview",
        description="Cheaper/faster model for classification and gap detection"
    )
    generation_provider: Optional[str] = Field(
        default="auto",
        description="LLM provider for draft generation (auto | gemini | claude | groq | local | mock)"
    )
    generation_model: str = Field(
        default="claude-sonnet-4-5",
        description="Higher-capability model for narrative draft generation"
    )
    claude_api_key: Optional[str] = Field(
        default="",
        description="Anthropic API key"
    )
    gemini_api_key: Optional[str] = Field(
        default="",
        description="Google Gemini API key"
    )
    groq_api_key: Optional[str] = Field(
        default="",
        description="Groq API key"
    )
    local_base_url: Optional[str] = Field(
        default="http://127.0.0.1:11434/v1",
        description="Base URL for a local or OpenAI-compatible endpoint (e.g. Ollama, LM Studio, vLLM)"
    )
    local_api_key: Optional[str] = Field(
        default="",
        description="Optional API key for local/OpenAI-compatible endpoint"
    )
    mock_google_export: bool = Field(
        default=True,
        description="Flag to stub Google Docs export (True = mock mode, False = live mode)"
    )
    google_credentials_path: Optional[str] = Field(
        default="credentials.json",
        description="Path to Google Cloud OAuth credentials JSON file"
    )
    system_prompt: str = Field(
        ...,
        description="Master system prompt for drafting assistant"
    )
    tone_of_voice_prompt: str = Field(
        ...,
        description="Agency house tone-of-voice prompt"
    )
    weight_won: Optional[float] = Field(
        default=1.25,
        description="Retrieval biasing multiplier for won proposals (e.g. 1.25 for +25%)"
    )
    weight_lost: Optional[float] = Field(
        default=0.90,
        description="Retrieval biasing multiplier for lost proposals (e.g. 0.90 for -10%)"
    )
    hubspot_api_key: Optional[str] = Field(
        default="",
        description="HubSpot Private App Access Token or API Key"
    )
    hubspot_portal_id: Optional[str] = Field(
        default="",
        description="HubSpot Portal / Account ID"
    )
    agency_name: Optional[str] = Field(
        default="Another Marketing Agency",
        description="White-label company or agency name"
    )
    product_tagline: Optional[str] = Field(
        default="RFP Response Assistant",
        description="White-label subtitle shown beneath the company name"
    )
    logo_light: Optional[str] = Field(
        default="",
        description="Optional uploaded logo data URI for light mode"
    )
    logo_dark: Optional[str] = Field(
        default="",
        description="Optional uploaded logo data URI for dark mode"
    )
    accent_color: Optional[str] = Field(
        default="",
        description="Optional hex override for primary accent colour (light mode)"
    )
    accent_dark_color: Optional[str] = Field(
        default="",
        description="Optional hex override for primary accent colour (dark mode)"
    )
    danger_color: Optional[str] = Field(
        default="",
        description="Optional hex override for error/danger colour"
    )
    warning_color: Optional[str] = Field(
        default="",
        description="Optional hex override for warning/gap colour"
    )
    success_color: Optional[str] = Field(
        default="",
        description="Optional hex override for success colour"
    )
    setup_completed: bool = Field(
        default=False,
        description="Whether initial onboarding setup has been completed"
    )
    trial_mode: bool = Field(
        default=True,
        description="Whether the workspace is showing trial/sample data guidance"
    )
    surface_tone: Optional[str] = Field(
        default="stone",
        description="Canvas/surface tone preset (stone | parchment | slate | neutral)"
    )
    font_preset: Optional[str] = Field(
        default="sans",
        description="Typography preset (sans | serif | plex)"
    )
    radius_preset: Optional[str] = Field(
        default="balanced",
        description="Corner radius preset (sharp | balanced | soft)"
    )
    doc_page_size: Optional[str] = Field(default="a4", description="Export page size (a4 | letter)")
    doc_different_first_page: bool = Field(default=True, description="Hide running header/footer on cover page")
    doc_cover_show_legal_footer: bool = Field(default=True, description="Show legal/company footer line on cover page")
    doc_show_cover_accent_bar: bool = Field(default=True, description="Show top accent bar on cover page")
    doc_cover_show_tagline: bool = Field(default=False, description="Show internal product tagline on exported cover kicker")
    doc_cover_subtitle: Optional[str] = Field(default="Proposal Response")
    doc_show_toc: bool = Field(default=True, description="Include contents list on cover page")
    doc_show_page_numbers: bool = Field(default=True, description="Include Page X of Y numbering in footer")
    doc_header_text: Optional[str] = Field(default="")
    doc_header_show_client: bool = Field(default=True)
    doc_header_logo: Optional[str] = Field(default="")
    doc_header_image_position: Optional[str] = Field(default="left")
    doc_footer_text: Optional[str] = Field(default="Confidential — prepared for {{client_name}}")
    doc_footer_image: Optional[str] = Field(default="")
    doc_footer_image_position: Optional[str] = Field(default="none")
    doc_company_legal_name: Optional[str] = Field(default="")
    doc_company_jurisdiction: Optional[str] = Field(default="")
    doc_company_reg_number: Optional[str] = Field(default="")
    doc_vat_number: Optional[str] = Field(default="")
    doc_registered_address: Optional[str] = Field(default="")
    doc_contact_line: Optional[str] = Field(default="")
    tov_learn_from_won: bool = Field(default=True, description="Automatically pull won past proposals as tone-of-voice exemplars")
    tov_banned_phrases: Optional[str] = Field(default="", description="Comma- or newline-separated clichés to avoid")
    tov_uk_english: bool = Field(default=True, description="Enforce British English spelling and date conventions")
    require_approval_for_export: bool = Field(default=False, description="Hard-gate non-draft PDF/DOCX/Google Docs exports until approved")
    editors_see_margin: bool = Field(default=True, description="Allow editor role to view internal cost rates and gross margin")


class ProviderModelsRequest(BaseModel):
    provider: Literal["gemini", "claude", "groq", "local", "mock"]
    api_key: Optional[str] = None
    base_url: Optional[str] = None


class ProviderModelOption(BaseModel):
    id: str
    label: str


class ProviderModelsResponse(BaseModel):
    provider: str
    models: List[ProviderModelOption] = Field(default_factory=list)
    source: str = Field(default="live")
    error: Optional[str] = None


class SettingsResponse(SettingsBase):
    id: int = Field(default=1, description="Singleton settings row ID (always 1)")
    managed_by_env: List[str] = Field(
        default_factory=list,
        description="Integration fields currently supplied via server environment variables",
    )

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Config Bundle Import/Export Schemas (secrets strictly excluded)
# ---------------------------------------------------------------------------

class ConfigBundleApplyRequest(BaseModel):
    bundle: Dict[str, Any]
    preview: bool = Field(default=True, description="When true, returns diff summary without mutating the DB.")


class ConfigBundleResponse(BaseModel):
    applied: bool
    preview: bool
    changes: List[Dict[str, Any]] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Auth / RBAC / Audit Schemas
# ---------------------------------------------------------------------------

class AuthStatusResponse(BaseModel):
    auth_mode: str
    provider_label: str
    authenticated: bool
    needs_bootstrap: bool
    bootstrap_token_required: bool = False
    sso_configured: bool
    sso_issuer: str = ""
    encryption_enabled: bool = False
    user: Optional[Dict[str, Any]] = None


NewPassword = Annotated[str, Field(min_length=8, max_length=200)]


class AuthBootstrapRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    full_name: str = Field(default="", max_length=120)
    password: NewPassword
    bootstrap_token: str = Field(default="", max_length=200)


class AuthLoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    password: str = Field(..., min_length=1, max_length=200)


class UserCreateRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    full_name: str = Field(default="", max_length=120)
    role: Literal["admin", "brand_lead", "editor", "viewer"] = "editor"
    password: Optional[NewPassword] = None


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=200)
    new_password: NewPassword


class PasswordResetCheck(BaseModel):
    token: str = Field(..., min_length=20, max_length=200)


class PasswordResetRequest(PasswordResetCheck):
    password: NewPassword


class PasswordResetLink(BaseModel):
    email: str
    token: str
    expires_at: float


class UserResponse(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    provider: str
    created_at: Optional[str] = None


class AuditLogEntry(BaseModel):
    id: int
    actor_email: str
    actor_role: str
    action: str
    target_type: str
    target_id: str
    summary: str
    created_at: Optional[str] = None


# ---------------------------------------------------------------------------
# Review Comments, Final Approval & Case-by-Case RFP Pricing Schemas
# ---------------------------------------------------------------------------

class ReviewCommentCreate(BaseModel):
    body: str = Field(..., min_length=1, max_length=4000)
    section_id: Optional[int] = None


class ReviewCommentUpdate(BaseModel):
    status: Literal["open", "resolved"]


class ReviewCommentResponse(BaseModel):
    id: int
    rfp_id: int
    section_id: Optional[int] = None
    author_email: str
    author_role: str
    body: str
    status: str
    resolved_by: Optional[str] = ""
    created_at: Optional[str] = None


class ApprovalUpdate(BaseModel):
    approval_status: Literal["draft", "in_review", "changes_requested", "approved"]
    approval_notes: Optional[str] = Field(default="", max_length=2000)
    content_version: Optional[str] = Field(
        default=None,
        max_length=128,
        description="content_version of the bid as the reviewer read it. Required to approve.",
    )


class RFPPriceLineCreate(BaseModel):
    price_item_id: Optional[int] = None
    description: str = Field(..., min_length=1, max_length=300)
    unit: Literal["day rate", "fixed", "monthly retainer"] = "day rate"
    master_amount: float = Field(default=0, ge=0, le=MAX_MONEY)
    override_amount: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY)
    cost_rate: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY)
    vat_rate: Optional[Literal["", "standard_20", "zero_0", "exempt"]] = ""
    quantity: float = Field(default=1, gt=0, le=MAX_QUANTITY)
    line_discount_pct: float = Field(default=0, ge=0, le=100)
    discount_reason: Optional[str] = Field(default="", max_length=120)
    internal_note: Optional[str] = Field(default="", max_length=1000)
    included: bool = True


class RFPPriceLineUpdate(BaseModel):
    description: Optional[str] = Field(default=None, min_length=1, max_length=300)
    unit: Optional[Literal["day rate", "fixed", "monthly retainer"]] = None
    override_amount: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY)
    cost_rate: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY)
    vat_rate: Optional[Literal["", "standard_20", "zero_0", "exempt"]] = None
    clear_cost_rate: bool = False
    quantity: Optional[float] = Field(default=None, gt=0, le=MAX_QUANTITY)
    line_discount_pct: Optional[float] = Field(default=None, ge=0, le=100)
    discount_reason: Optional[str] = Field(default=None, max_length=120)
    internal_note: Optional[str] = Field(default=None, max_length=1000)
    included: Optional[bool] = None
    clear_override: bool = False


class RFPPricingSettingsUpdate(BaseModel):
    discount_type: Optional[Literal["none", "percent", "fixed"]] = None
    discount_value: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY)
    discount_reason: Optional[str] = Field(default=None, max_length=120)
    discount_internal_note: Optional[str] = Field(default=None, max_length=1000)
    vat_mode: Optional[Literal["ex_vat", "uk_20", "exempt"]] = None


class SettingsUpdate(BaseModel):
    classification_provider: Optional[str] = None
    classification_model: Optional[str] = Field(None, min_length=1)
    generation_provider: Optional[str] = None
    generation_model: Optional[str] = Field(None, min_length=1)
    claude_api_key: Optional[str] = None
    gemini_api_key: Optional[str] = None
    groq_api_key: Optional[str] = None
    local_base_url: Optional[str] = None
    local_api_key: Optional[str] = None
    mock_google_export: Optional[bool] = None
    google_credentials_path: Optional[str] = None
    system_prompt: Optional[str] = Field(None, min_length=10)
    tone_of_voice_prompt: Optional[str] = Field(None, min_length=10)
    weight_won: Optional[float] = Field(default=None, ge=0, le=100)
    weight_lost: Optional[float] = Field(default=None, ge=0, le=100)
    hubspot_api_key: Optional[str] = None
    hubspot_portal_id: Optional[str] = None
    agency_name: Optional[str] = Field(None, max_length=120)
    product_tagline: Optional[str] = Field(None, max_length=120)
    logo_light: Optional[str] = Field(None, max_length=650000)
    logo_dark: Optional[str] = Field(None, max_length=650000)
    accent_color: Optional[str] = Field(None, max_length=16)
    accent_dark_color: Optional[str] = Field(None, max_length=16)
    danger_color: Optional[str] = Field(None, max_length=16)
    warning_color: Optional[str] = Field(None, max_length=16)
    success_color: Optional[str] = Field(None, max_length=16)
    setup_completed: Optional[bool] = None
    trial_mode: Optional[bool] = None
    surface_tone: Optional[Literal["stone", "parchment", "slate", "neutral"]] = None
    font_preset: Optional[Literal["sans", "serif", "plex"]] = None
    radius_preset: Optional[Literal["sharp", "balanced", "soft"]] = None
    doc_page_size: Optional[Literal["a4", "letter"]] = None
    doc_different_first_page: Optional[bool] = None
    doc_cover_show_legal_footer: Optional[bool] = None
    doc_show_cover_accent_bar: Optional[bool] = None
    doc_cover_show_tagline: Optional[bool] = None
    doc_cover_subtitle: Optional[str] = Field(None, max_length=120)
    doc_show_toc: Optional[bool] = None
    doc_show_page_numbers: Optional[bool] = None
    doc_header_text: Optional[str] = Field(None, max_length=200)
    doc_header_show_client: Optional[bool] = None
    doc_header_logo: Optional[str] = Field(None, max_length=650000)
    doc_header_image_position: Optional[Literal["left", "right", "none"]] = None
    doc_footer_text: Optional[str] = Field(None, max_length=240)
    doc_footer_image: Optional[str] = Field(None, max_length=650000)
    doc_footer_image_position: Optional[Literal["left", "center", "right", "none"]] = None
    doc_company_legal_name: Optional[str] = Field(None, max_length=160)
    doc_company_jurisdiction: Optional[str] = Field(None, max_length=120)
    doc_company_reg_number: Optional[str] = Field(None, max_length=80)
    doc_vat_number: Optional[str] = Field(None, max_length=80)
    doc_registered_address: Optional[str] = Field(None, max_length=240)
    doc_contact_line: Optional[str] = Field(None, max_length=160)
    tov_learn_from_won: Optional[bool] = None
    tov_banned_phrases: Optional[str] = Field(None, max_length=1000)
    tov_uk_english: Optional[bool] = None
    require_approval_for_export: Optional[bool] = None
    editors_see_margin: Optional[bool] = None

    @field_validator("logo_light", "logo_dark", "doc_header_logo", "doc_footer_image")
    @classmethod
    def validate_logo_uri(cls, v: Optional[str]) -> Optional[str]:
        if not v:
            return ""
        allowed = (
            "data:image/png;base64,",
            "data:image/jpeg;base64,",
            "data:image/webp;base64,",
            "data:image/svg+xml;base64,",
        )
        if not v.startswith(allowed):
            raise ValueError("Logo must be a base64 PNG, JPEG, WebP, or SVG image data URI.")
        from app.services.doc_common import MAX_LOGO_PIXELS, raster_logo_size

        size = raster_logo_size(v)
        if size and size[0] * size[1] > MAX_LOGO_PIXELS:
            raise ValueError("This image is too big. Use one no larger than 4000 × 4000 pixels.")
        return v

    @field_validator("accent_color", "accent_dark_color", "danger_color", "warning_color", "success_color")
    @classmethod
    def validate_hex_color(cls, v: Optional[str]) -> Optional[str]:
        if not v or not v.strip():
            return ""
        import re
        cleaned = v.strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", cleaned):
            raise ValueError("Color must be a 6-digit hex value such as #0B6670.")
        return cleaned.upper()


# ---------------------------------------------------------------------------
# Services Schemas
# ---------------------------------------------------------------------------

class ServiceBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=200, description="Unique service discipline name")


class ServiceCreate(ServiceBase):
    pass


class ServiceUpdate(ServiceBase):
    pass


class ServiceResponse(BaseModel):
    name: str
    id: int = Field(..., description="Unique service identifier")

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Section Schemas (F06, F09, F10)
# ---------------------------------------------------------------------------

class SectionBase(BaseModel):
    heading: str = Field(..., description="Section heading")
    original_text: str = Field(..., description="Original requirement or prompt text")
    sort_order: int = Field(default=0, description="1-indexed sequence order")


class SectionCreate(BaseModel):
    heading: Optional[str] = None
    original_text: Optional[str] = None
    classification: Optional[str] = None
    sort_order: Optional[int] = Field(default=None, ge=0, le=1_000_000)

    model_config = ConfigDict(coerce_numbers_to_str=True)


class SectionUpdate(BaseModel):
    """Only the fields actually sent are written."""

    heading: Optional[str] = None
    original_text: Optional[str] = None
    classification: Optional[str] = None
    confidence: Optional[Literal["high", "medium", "low"]] = None
    clarifying_question: Optional[str] = None
    suggested_default: Optional[str] = None
    draft_content: Optional[str] = None
    final_content: Optional[str] = None
    status: Optional[str] = None
    sort_order: Optional[int] = Field(default=None, ge=0, le=1_000_000)
    word_limit: Optional[int] = Field(default=None, ge=0, le=1_000_000)

    model_config = ConfigDict(coerce_numbers_to_str=True)

    @field_validator("heading", "original_text", "classification", "status", "sort_order")
    @classmethod
    def reject_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("This field cannot be empty.")
        return v


class SectionResponse(SectionBase):
    id: int
    rfp_id: int
    classification: Optional[str] = None
    confidence: Optional[str] = None
    clarifying_question: Optional[str] = None
    suggested_default: Optional[str] = None
    draft_content: Optional[str] = None
    draft_engine: Optional[str] = Field(default="", description="Engine that wrote the draft; 'mock' is built-in sample text")
    draft_model: Optional[str] = ""
    final_content: Optional[str] = None
    status: str = Field(default="pending")
    sort_order: StoredOrder = 0
    word_limit: StoredInt = None

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Note & Open Question Schemas (F17, F20)
# ---------------------------------------------------------------------------

class SectionOrder(BaseModel):
    section_ids: List[int] = Field(default_factory=list, max_length=1000)


class NoteCreate(BaseModel):
    raw_content: str = Field(..., min_length=1, description="Note raw text content")
    section_id: Optional[int] = Field(default=None, description="Nullable section ID (None = whole RFP)")

    @field_validator("raw_content")
    @classmethod
    def validate_raw_content_not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Note content cannot be empty or whitespace")
        return cleaned


class NoteResponse(BaseModel):
    id: int
    rfp_id: int
    section_id: Optional[int] = None
    raw_content: str
    created_at: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class OpenQuestionUpdate(BaseModel):
    resolution: str = Field(..., description="Resolution text resolving the open question")
    status: Optional[Literal["open", "resolved"]] = Field(default="resolved")


class OpenQuestionResponse(BaseModel):
    id: int
    rfp_id: int
    section_id: Optional[int] = None
    question: str
    status: str = Field(default="open")
    resolution: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Provenance & Draft Generation Schemas (F18, F21)
# ---------------------------------------------------------------------------

ProvenanceSource = Literal["notes", "rag", "boilerplate", "pricing", "gap"]


class ProvenanceItem(BaseModel):
    source: ProvenanceSource = Field(..., description="Origin source category")
    text: str = Field(..., description="Excerpt or descriptive snippet from this source")
    reference: str = Field(default="", description="Human-readable citation or reference")


class DraftGenerateResponse(BaseModel):
    section_id: int
    draft_content: str
    status: str
    provenance: List[ProvenanceItem] = Field(default_factory=list)
    engine: Literal["mock", "claude", "gemini"] = Field(
        default="mock", description="Which engine produced the draft — never hidden from the user"
    )
    model: str = Field(default="", description="Model identifier used (or 'mock-deterministic')")


# ---------------------------------------------------------------------------
# RFP Schemas (F01, F06, F07, F26)
# ---------------------------------------------------------------------------

class RFPCreate(BaseModel):
    client_name: str = Field(..., min_length=1, description="Client name")
    value: Optional[BidValue] = Field(default=None, description="Estimated deal value")
    date_submitted: Optional[DateText] = Field(default=None, description="Submission deadline / date")
    deadline: Optional[DateText] = Field(default=None, description="Submission deadline date (YYYY-MM-DD)")
    budget_type: Optional[str] = Field(default="fixed", description="Budget type (e.g. fixed, under_budget, unknown, retainer, time_and_materials)")
    budget_notes: Optional[str] = Field(default=None, description="Contextual budget notes")
    raw_details: Optional[str] = Field(default=None, description="Pasted RFP brief, specification, or full requirements text")
    status: Optional[str] = Field(default="draft", description="RFP status")
    bid_owner: Optional[str] = Field(default="", description="Assigned bid lead or account owner")
    services: Optional[List[Union[int, str]]] = Field(default_factory=list, description="List of service IDs")
    service_ids: Optional[List[int]] = Field(default=None, description="Alternative key for service IDs")


class RFPUploadDetails(BaseModel):
    """Optional details sent alongside an uploaded document."""

    date_submitted: Optional[DateText] = None
    deadline: Optional[DateText] = None
    budget_type: Optional[str] = None
    budget_notes: Optional[str] = None
    raw_details: Optional[str] = None

    model_config = ConfigDict(coerce_numbers_to_str=True)


class RFPUpdate(BaseModel):
    """Only the fields actually sent are written."""

    client_name: Optional[str] = None
    value: Optional[BidValue] = None
    date_submitted: Optional[DateText] = None
    deadline: Optional[DateText] = None
    budget_type: Optional[str] = None
    budget_notes: Optional[str] = None
    raw_details: Optional[str] = None
    status: Optional[str] = None
    bid_owner: Optional[str] = None
    outcome_feedback: Optional[str] = None
    feedback_category: Optional[str] = None
    learning_note: Optional[str] = None
    exclude_from_learning: Optional[bool] = None
    source_document: Optional[str] = None
    final_doc_link: Optional[str] = None
    hubspot_deal_id: Optional[str] = None
    salesforce_opportunity_id: Optional[str] = None
    local_only: Optional[bool] = None
    services: Optional[Union[List[Union[int, str]], str]] = None
    service_ids: Optional[Union[List[Union[int, str]], str]] = None

    model_config = ConfigDict(coerce_numbers_to_str=True)

    @field_validator("client_name", "status")
    @classmethod
    def reject_blank(cls, v: Optional[str]) -> str:
        if not (v or "").strip():
            raise ValueError("This field cannot be empty.")
        return v


class RFPListItem(BaseModel):
    id: int
    client_name: str
    value: StoredNumber = None
    date_submitted: StoredText = None
    deadline: StoredText = None
    budget_type: Optional[str] = None
    budget_notes: Optional[str] = None
    status: StoredStatus = "draft"
    bid_owner: Optional[str] = ""
    outcome_feedback: Optional[str] = None
    feedback_category: Optional[str] = ""
    learning_note: Optional[str] = ""
    exclude_from_learning: Optional[bool] = False
    source_document: Optional[str] = None
    final_doc_link: Optional[str] = None
    hubspot_deal_id: Optional[str] = None
    salesforce_opportunity_id: Optional[str] = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    services: List[Any] = Field(default_factory=list)
    sections_count: Optional[int] = 0
    open_questions_count: Optional[int] = 0

    model_config = ConfigDict(from_attributes=True)


class RFPDetailResponse(BaseModel):
    id: int
    client_name: str
    value: StoredNumber = None
    date_submitted: StoredText = None
    deadline: StoredText = None
    budget_type: Optional[str] = None
    budget_notes: Optional[str] = None
    raw_details: Optional[str] = None
    status: StoredStatus = "draft"
    bid_owner: Optional[str] = ""
    outcome_feedback: Optional[str] = None
    feedback_category: Optional[str] = ""
    learning_note: Optional[str] = ""
    exclude_from_learning: Optional[bool] = False
    local_only: Optional[bool] = False
    approval_status: Optional[str] = "draft"
    approved_by: Optional[str] = ""
    approved_at: Optional[str] = ""
    approval_notes: Optional[str] = ""
    source_document: Optional[str] = None
    final_doc_link: Optional[str] = None
    hubspot_deal_id: Optional[str] = None
    salesforce_opportunity_id: Optional[str] = ""
    last_edited_by: Optional[str] = ""
    content_version: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    services: List[Any] = Field(default_factory=list)
    sections: List[SectionResponse] = Field(default_factory=list)
    notes: List[NoteResponse] = Field(default_factory=list)
    open_questions: List[OpenQuestionResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class RFPUploadResponse(BaseModel):
    rfp_id: int
    sections_count: int
    client_name: Optional[str] = None
    message: Optional[str] = None
    sections: Optional[List[SectionResponse]] = None


# ---------------------------------------------------------------------------
# Classification Schemas (F08, F09)
# ---------------------------------------------------------------------------

class ClassificationResult(BaseModel):
    section_id: Optional[Union[int, str]] = None
    heading: str
    original_text: Optional[str] = None
    classification: str
    confidence: Optional[str] = "high"
    clarifying_question: Optional[str] = None
    suggested_default: Optional[str] = None


class ClassifyResponse(BaseModel):
    status: str = "ok"
    classified_count: int
    sections: List[ClassificationResult]


# ---------------------------------------------------------------------------
# Knowledge Base Schemas (F11, F12, F13, F16)
# ---------------------------------------------------------------------------

KBType = Literal["past_proposal", "case_study", "testimonial", "pitch_deck", "boilerplate"]
KBOutcome = Literal["won", "lost", "n/a"]


class KBDocumentBase(BaseModel):
    title: str = Field(..., min_length=1, description="Document title")
    content: str = Field(..., min_length=1, description="Document text content")
    type: str = Field(..., description="'past_proposal'|'case_study'|'testimonial'|'pitch_deck'|'boilerplate'")
    outcome: Optional[str] = Field(default="n/a", description="'won'|'lost'|'n/a'")
    service_ids: Optional[List[int]] = Field(default_factory=list, description="Associated service IDs")
    exclude_from_learning: bool = Field(default=False, description="Exclude from RAG retrieval, TOV learning, and outcome benchmarking")
    sector: Optional[str] = Field(default="", max_length=120)
    client_nameable: bool = Field(default=True)
    key_metrics: Optional[str] = Field(default="", max_length=400)
    accreditation_expiry: Optional[str] = Field(default="", max_length=32)


class KBDocumentCreate(KBDocumentBase):
    pass


class KBDocumentUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1)
    content: Optional[str] = Field(default=None, min_length=1)
    type: Optional[str] = None
    outcome: Optional[str] = None
    service_ids: Optional[List[int]] = None
    exclude_from_learning: Optional[bool] = None
    sector: Optional[str] = Field(default=None, max_length=120)
    client_nameable: Optional[bool] = None
    key_metrics: Optional[str] = Field(default=None, max_length=400)
    accreditation_expiry: Optional[str] = Field(default=None, max_length=32)


class KBDocumentResponse(BaseModel):
    id: int
    title: str
    content: str
    type: str
    outcome: Optional[str] = "n/a"
    exclude_from_learning: bool = False
    sector: Optional[str] = ""
    client_nameable: bool = True
    key_metrics: Optional[str] = ""
    accreditation_expiry: Optional[str] = ""
    services: List[int] = Field(default_factory=list)
    service_ids: List[int] = Field(default_factory=list)
    similarity_score: Optional[float] = None
    created_at: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Structured Pricing Schemas (F14, F15)
# ---------------------------------------------------------------------------

PricingUnit = Literal["day rate", "fixed", "monthly retainer"]


class PriceItemBase(BaseModel):
    service_id: Optional[int] = Field(default=None, description="Foreign key to services table")
    description: str = Field(..., min_length=1, description="Description of the role, deliverable, or retainer")
    unit: PricingUnit = Field(..., description="Pricing unit ('day rate', 'fixed', 'monthly retainer')")
    amount: float = Field(..., ge=0.0, le=MAX_MONEY, description="Monetary amount in GBP, must be non-negative")

    @field_validator("description")
    @classmethod
    def validate_description_not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Description cannot be empty or whitespace")
        return cleaned


class PriceItemCreate(PriceItemBase):
    pass


class PriceItemUpdate(BaseModel):
    service_id: Optional[int] = None
    description: Optional[str] = None
    unit: Optional[PricingUnit] = None
    amount: Optional[float] = Field(default=None, ge=0.0, le=MAX_MONEY)

    @field_validator("description")
    @classmethod
    def validate_description_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            cleaned = v.strip()
            if not cleaned:
                raise ValueError("Description cannot be empty or whitespace")
            return cleaned
        return v


class PriceItemResponse(BaseModel):
    id: int
    service_id: Optional[int] = None
    service_name: Optional[str] = None
    description: str
    unit: str
    amount: float

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Export Schemas (F23, F24)
# ---------------------------------------------------------------------------

class ExportRequest(BaseModel):
    export_mode: Optional[Literal["mock", "live"]] = Field(
        default=None,
        description="Override export mode. If None, uses settings.mock_google_export."
    )


class GoogleCommentPayload(BaseModel):
    content: str
    quotedFileContent: Dict[str, Any]
    anchor: str


class GoogleCommentItem(BaseModel):
    section_id: Optional[int] = None
    question: str
    comment_payload: GoogleCommentPayload


class GoogleBatchUpdatePayload(BaseModel):
    requests: List[Dict[str, Any]] = Field(default_factory=list)


class GoogleExportPayload(BaseModel):
    create_document: Dict[str, Any]
    batch_update: GoogleBatchUpdatePayload
    comments: List[GoogleCommentItem] = Field(default_factory=list)


class ExportResponse(BaseModel):
    success: bool = True
    mode: str
    doc_id: str
    doc_url: str
    payload: GoogleExportPayload


