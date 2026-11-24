
from pydantic import BaseModel, Field
from enum import Enum
from typing import Optional
from datetime import datetime

# Eumérations pour les différents types de données

class PreflightStatus(str, Enum):
    ELIGIBLE = "ELIGIBLE"
    REJECTED = "REJECTED"

class DefectType(str, Enum):
    RUNTIME_ERROR   = "RUNTIME_ERROR"
    TYPE_ERROR      = "TYPE_ERROR"
    LOGIC_ERROR     = "LOGIC_ERROR"
    RESOURCE_LEAK   = "RESOURCE_LEAK"
    SECURITY        = "SECURITY"
    STYLE_VIOLATION = "STYLE_VIOLATION"

class Severity(str, Enum):
    LOW      = "LOW"
    MEDIUM   = "MEDIUM"
    HIGH     = "HIGH"
    CRITICAL = "CRITICAL"

class ValidationVerdict(str, Enum):
    ACCEPTED   = "ACCEPTED"
    REJECTED   = "REJECTED"
    REGRESSION = "REGRESSION"
    AUDIT_ONLY = "AUDIT_ONLY"



# Repository Analyzer

class TestProfile(BaseModel):
    has_tests       : bool
    test_count      : int
    test_files      : list[str]
    baseline_passed : int
    baseline_failed : int

class ProjectProfile(BaseModel):
    repo_url            : str
    local_path          : str
    commit_hash         : str
    python_version      : str
    preflight_status    : PreflightStatus
    preflight_message   : Optional[str] = None
    # --- Champs multi-langages (A1.2) ---
    detected_language   : str = "python"
    docker_image        : str = "sandbox-python:latest"
    build_file          : Optional[str] = None
    # ------------------------------------
    source_files        : list[str]
    dependencies        : list[str]
    test_profile        : TestProfile
    analysis_timestamp  : datetime = Field(default_factory=datetime.now)

# Detection Agent

class DefectCandidate(BaseModel):
    id           : str
    file_path    : str
    line_start   : int
    line_end     : int
    linter_rule  : str
    code_snippet : str
    defect_type  : DefectType
    description  : str
    confidence   : float = Field(ge=0.0, le=1.0)
    rag_context  : Optional[str] = None

# Analysis Agent
class DefectAnalysis(BaseModel):
    defect_id         : str
    root_cause        : str
    taxonomy          : str
    severity          : Severity
    priority          : int = Field(ge=1, le=10)
    affected_function : str
    impact            : str
    suggested_fix     : str


# Repair Agent
class RepairPatch(BaseModel):
    defect_id       : str
    file_path       : str
    search_block    : str
    replace_block   : str
    repro_test_code : str
    repro_test_file : str
    explanation     : str
    model_used      : str
    is_syntax_valid : bool = False

# Validation Agent
class ValidationResult(BaseModel):
    defect_id            : str
    patch_id             : str
    verdict              : ValidationVerdict
    repro_test_before    : bool
    repro_test_after     : bool
    regression_found     : bool
    tests_passed_before  : int
    tests_passed_after   : int
    tests_failed_after   : int
    iteration            : int = Field(ge=1, le=3)
    duration_seconds     : float
    error_output         : Optional[str] = None

# RAG Dynamique

class RepairExperience(BaseModel):
    experience_id   : str
    defect_type     : DefectType
    root_cause      : str
    linter_rule     : str
    search_block    : str
    replace_block   : str
    repro_test_code : str
    verdict         : ValidationVerdict
    model_used      : str
    created_at      : datetime = Field(default_factory=datetime.now)