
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

# =============================================================================
# US04 — ANALYSE ET CLASSIFICATION (Tâche K1.1 : Modèle DefectAnalysis)
# =============================================================================

class TaxonomyCategory(str, Enum):
    """Taxonomie officielle des défauts logiciels (K1.3)."""
    INITIALIZATION_ERROR  = "Erreur d'initialisation"
    BOUNDARY_CONDITION    = "Condition aux limites"
    RESOURCE_MANAGEMENT   = "Gestion de ressources"
    CONCURRENCY           = "Concurrence / Race condition"
    SECURITY_VULNERABILITY= "Vulnérabilité de sécurité"
    LOGIC_FLAW            = "Défaut de logique métier"
    TYPE_MISMATCH         = "Incompatibilité de types"
    API_MISUSE            = "Mauvaise utilisation d'API"
    CODE_STYLE            = "Qualité / Style de code"
    UNKNOWN               = "Inconnu"


class DefectAnalysis(BaseModel):
    """
    Résultat complet de l'analyse d'un défaut (US04).
    Produit par l'agent d'analyse après RCA, classification et priorisation.
    """
    defect_id          : str   = Field(...,  description="ID du DefectCandidate analysé (ex: DEF-001)")
    # K1.2 — Cause racine
    root_cause         : str   = Field(...,  description="Cause racine identifiée (RCA)")
    probable_cause     : str   = Field(...,  description="Hypothèse principale sur l'origine du bug")
    affected_function  : str   = Field(...,  description="Fonction / méthode / classe impactée")
    impact             : str   = Field(...,  description="Conséquence concrète sur l'exécution ou la sécurité")
    # K1.3 — Classification
    taxonomy           : TaxonomyCategory = Field(..., description="Catégorie taxonomique du défaut")
    cwe_id             : Optional[str] = Field(None, description="Identifiant CWE associé (ex: CWE-476)")
    # K1.4 — Priorisation
    severity           : Severity = Field(..., description="Niveau de sévérité : LOW / MEDIUM / HIGH / CRITICAL")
    priority           : int      = Field(..., ge=1, le=10, description="Priorité de correction de 1 (urgent) à 10 (faible)")
    confidence         : float    = Field(..., ge=0.0, le=1.0, description="Confiance de l'analyse entre 0.0 et 1.0")
    # Correction suggérée
    suggested_fix      : str   = Field(...,  description="Stratégie de correction recommandée")
    fix_complexity     : str   = Field(default="MEDIUM", description="Complexité estimée : LOW / MEDIUM / HIGH")
    # Méta
    model_used         : str   = Field(default="unknown", description="Modèle LLM utilisé pour l'analyse")
    rag_context_used   : bool  = Field(default=False, description="Indique si le RAG a enrichi l'analyse")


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

# =============================================================================
# US02 - RAG STATIQUE (Tâche A2.1 - Schéma Base de Connaissances)
# =============================================================================

class BuggyFixedExample(BaseModel):
    """Exemple concret d'un code erroné et de sa version corrigée."""
    description   : str = Field(..., description="Description du cas d'exemple")
    buggy_code    : str = Field(..., description="Extrait de code contenant le bug")
    fixed_code    : str = Field(..., description="Extrait de code après correction")
    explanation   : Optional[str] = Field(None, description="Explication du correctif apporté")


class KnowledgeDocument(BaseModel):
    """
    Schéma officiel d'une fiche de la Base de Connaissances (KB) pour le RAG Statique.
    Conforme aux spécifications de la tâche A2.1.
    """
    doc_id        : str = Field(..., description="Identifiant unique (ex: KB-PY-TYPE-001)")
    language      : str = Field(..., description="Langage ciblé (python, javascript, java, go, universal)")
    defect_type   : DefectType = Field(..., description="Type de défaut catégorisé")
    linter_rule   : Optional[str] = Field(None, description="Règle linter associée (ex: F821, E711, TS2322)")
    title         : str = Field(..., description="Titre explicite de la vulnérabilité/erreur")
    cause         : str = Field(..., description="Cause racine théorique du défaut")
    symptoms      : list[str] = Field(..., description="Liste des messages d'erreur ou comportements observés")
    fix_rule      : str = Field(..., description="Principe directeur de la correction à appliquer")
    examples      : list[BuggyFixedExample] = Field(default_factory=list, description="Exemples de code avant/après")
    source        : str = Field(..., description="Référence documentaire (CWE, PEP, docs officielles, etc.)")
    tags          : list[str] = Field(default_factory=list, description="Mots-clés pour le filtrage par métadonnées")
    created_at    : datetime = Field(default_factory=datetime.now)

    def to_rag_text(self) -> str:
        """
        Génère une représentation textuelle optimisée pour la vectorisation (embeddings).
        """
        symptoms_str = " | ".join(self.symptoms)
        examples_str = ""
        for idx, ex in enumerate(self.examples, 1):
            examples_str += f"\n[Exemple {idx}] {ex.description}\n-- Buggy:\n{ex.buggy_code}\n-- Fixed:\n{ex.fixed_code}\n"

        return (
            f"ID: {self.doc_id}\n"
            f"Langage: {self.language}\n"
            f"Type: {self.defect_type.value}\n"
            f"Règle: {self.linter_rule or 'N/A'}\n"
            f"Titre: {self.title}\n"
            f"Cause: {self.cause}\n"
            f"Symptômes: {symptoms_str}\n"
            f"Correction: {self.fix_rule}\n"
            f"Source: {self.source}\n"
            f"Exemples:{examples_str}"
        )

# =============================================================================
# DETECTION AGENT (US03 - Tâche A3.1 : Schéma DefectCandidate)
# =============================================================================

class DetectionSource(str, Enum):
    LINTER = "linter"
    LLM = "llm"
    HYBRID = "hybrid"


class DefectCandidate(BaseModel):
    """
    Contrat Pydantic représentant une anomalie détectée dans le code.
    Conforme aux spécifications de la tâche A3.1 (Localisation, Preuve, Type, Confiance).
    """
    id               : str = Field(..., description="Identifiant unique du défaut (ex: DEF-001)")
    language         : str = Field(default="python", description="Langage du fichier analysé")
    file_path        : str = Field(..., description="Chemin relatif du fichier affecté")
    line_start       : int = Field(..., ge=1, description="Ligne de début de l'anomalie")
    line_end         : int = Field(..., ge=1, description="Ligne de fin de l'anomalie")
    code_snippet     : str = Field(..., description="Extrait de code exact contenant le problème")
    defect_type      : DefectType = Field(..., description="Type de défaut catégorisé")
    linter_rule      : Optional[str] = Field(None, description="Règle linter associée (ex: B006, eqeqeq)")
    description      : str = Field(..., description="Description concise du problème détecté")
    evidence         : str = Field(..., description="Preuve concrète (message d'erreur linter ou déduction LLM)")
    confidence       : float = Field(ge=0.0, le=1.0, description="Score de confiance entre 0.0 et 1.0")
    detection_source : DetectionSource = Field(default=DetectionSource.LINTER, description="Origine du signal")
    rag_context      : Optional[str] = Field(None, description="Connaissance RAG associée pour guider la réparation")

    # =============================================================================
# US04 — ANALYSE ET CLASSIFICATION (Tâche K1.1 : Modèle DefectAnalysis)
# =============================================================================

class TaxonomyCategory(str, Enum):
    """Taxonomie officielle des défauts logiciels (K1.3)."""
    INITIALIZATION_ERROR   = "Erreur d'initialisation"
    BOUNDARY_CONDITION     = "Condition aux limites"
    RESOURCE_MANAGEMENT    = "Gestion de ressources"
    CONCURRENCY            = "Concurrence / Race condition"
    SECURITY_VULNERABILITY = "Vulnérabilité de sécurité"
    LOGIC_FLAW             = "Défaut de logique métier"
    TYPE_MISMATCH          = "Incompatibilité de types"
    API_MISUSE             = "Mauvaise utilisation d'API"
    CODE_STYLE             = "Qualité / Style de code"
    UNKNOWN                = "Inconnu"


class DefectAnalysis(BaseModel):
    """
    Résultat complet de l'analyse d'un défaut (US04).
    Produit par l'agent d'analyse après RCA, classification et priorisation.
    """
    defect_id          : str   = Field(...,  description="ID du DefectCandidate analysé (ex: DEF-001)")
    # K1.2 — Cause racine
    root_cause         : str   = Field(...,  description="Cause racine identifiée (RCA)")
    probable_cause     : str   = Field(...,  description="Hypothèse principale sur l'origine du bug")
    affected_function  : str   = Field(...,  description="Fonction / méthode / classe impactée")
    impact             : str   = Field(...,  description="Conséquence concrète sur l'exécution ou la sécurité")
    # K1.3 — Classification
    taxonomy           : TaxonomyCategory = Field(..., description="Catégorie taxonomique du défaut")
    cwe_id             : Optional[str] = Field(None, description="Identifiant CWE associé (ex: CWE-476)")
    # K1.4 — Priorisation
    severity           : Severity = Field(..., description="Niveau de sévérité : LOW / MEDIUM / HIGH / CRITICAL")
    priority           : int      = Field(..., ge=1, le=10, description="Priorité de 1 (urgent) à 10 (faible)")
    confidence         : float    = Field(..., ge=0.0, le=1.0, description="Confiance de l'analyse entre 0.0 et 1.0")
    # Correction suggérée
    suggested_fix      : str   = Field(...,  description="Stratégie de correction recommandée")
    fix_complexity     : str   = Field(default="MEDIUM", description="Complexité : LOW / MEDIUM / HIGH")
    # Méta
    model_used         : str   = Field(default="unknown", description="Modèle LLM utilisé")
    rag_context_used   : bool  = Field(default=False, description="RAG utilisé pour enrichir l'analyse")