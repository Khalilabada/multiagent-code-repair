
from pydantic import BaseModel, Field
from enum import Enum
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
    preflight_message   : str | None = None
    # --- Champs multi-langages (A1.2) ---
    detected_language   : str = "python"
    docker_image        : str = "sandbox-python:latest"
    build_file          : str | None = None
    # ------------------------------------
    source_files        : list[str]
    dependencies        : list[str]
    test_profile        : TestProfile
    analysis_timestamp  : datetime = Field(default_factory=datetime.now)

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
    cwe_id             : str | None = Field(None, description="Identifiant CWE associé (ex: CWE-476)")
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


# =============================================================================
# US05 — CORRECTION AUTOMATIQUE (K2.1 : Modèle RepairPatch & PatchReview)
# =============================================================================

class RepairStrategy(str, Enum):
    """Stratégie de correction appliquée (K2.1)."""
    MINIMAL_REPLACE    = "minimal_replace"
    GUARD_CONDITION    = "guard_condition"
    RESOURCE_CONTEXT   = "resource_context"
    SECURITY_HARDENING = "security_hardening"
    REFACTOR_LOCAL     = "refactor_local"


class PatchReviewStatus(str, Enum):
    """Verdict de la revue automatique avant validation Docker (K2.4)."""
    APPROVED         = "APPROVED"
    NEEDS_REVISION   = "NEEDS_REVISION"
    REJECTED         = "REJECTED"


class RepairPatch(BaseModel):
    """
    Contrat Pydantic d'un correctif généré par l'Agent de Réparation (K2.1).
    """
    patch_id        : str = Field(default="PATCH-001", description="Identifiant unique du patch")
    defect_id       : str = Field(..., description="ID du DefectCandidate/DefectAnalysis ciblé")
    file_path       : str = Field(..., description="Chemin relatif du fichier modifié")
    line_start      : int = Field(default=1, ge=1, description="Ligne de début ciblée")
    line_end        : int = Field(default=1, ge=1, description="Ligne de fin ciblée")
    search_block    : str = Field(..., description="Bloc exact à remplacer dans le fichier")
    replace_block   : str = Field(..., description="Nouveau code corrigé")
    unified_diff    : str = Field(default="", description="Diff unifié lisible (format git diff)")
    explanation     : str = Field(..., description="Explication claire de la correction")
    strategy        : RepairStrategy = Field(default=RepairStrategy.MINIMAL_REPLACE, description="Stratégie de correction")
    confidence      : float = Field(default=0.85, ge=0.0, le=1.0, description="Confiance du correctif")
    repro_test_code : str = Field(default="", description="Test unitaire de reproduction (TDD)")
    repro_test_file : str = Field(default="", description="Chemin du fichier de test de reproduction")
    model_used      : str = Field(default="unknown", description="Modèle LLM utilisé")
    is_syntax_valid : bool = Field(default=False, description="Syntaxe vérifiée avant application")
    add_imports     : list[str] = Field(default_factory=list, description="Imports de la bibliothèque standard ajoutés automatiquement en tête de fichier")
    static_issues   : list[str] = Field(default_factory=list, description="Problèmes détectés par les garde-fous déterministes (import manquant, mauvaise ligne, test tautologique)")
    experiences_used: list[str] = Field(default_factory=list, description="Expériences du RAG dynamique (US07) injectées dans le prompt")


class PatchReview(BaseModel):
    """Résultat de la revue automatique du patch (K2.4)."""
    patch_id         : str
    defect_id        : str
    status           : PatchReviewStatus
    is_coherent      : bool = Field(..., description="Le patch cible bien le défaut et le bon fichier")
    is_minimal_scope : bool = Field(..., description="La portée de modification reste minimale")
    regression_risk  : str  = Field(..., description="LOW | MEDIUM | HIGH")
    issues_found     : list[str] = Field(default_factory=list)
    review_score     : float = Field(..., ge=0.0, le=1.0)
    summary          : str

# =============================================================================
# US06 — TESTS ET VALIDATION (K3.1 : Modèles TestRunResult & ValidationResult)
# =============================================================================

class TestRunResult(BaseModel):
    """Résultat brut d'une exécution pytest dans la sandbox (K3.2)."""
    __test__ = False  # empêche pytest de prendre ce modèle pour une classe de test

    passed        : int = 0
    failed        : int = 0
    errors        : int = 0
    skipped       : int = 0
    passed_tests  : list[str] = Field(default_factory=list, description="IDs pytest des tests réussis")
    failed_tests  : list[str] = Field(default_factory=list, description="IDs des tests en échec ou en erreur")
    exit_code     : int = Field(default=-1, description="Code de sortie pytest (0 OK, 1 échecs, 2 interrompu, 5 aucun test)")
    timed_out     : bool = False
    mode          : str = Field(default="docker", description="docker | local")
    duration_seconds : float = 0.0
    progress_percent : int | None = Field(default=None, description="Avancement de la suite à l'interruption (timeout), si connu")
    output        : str = Field(default="", description="Fin de la sortie pytest (traces)")

    @property
    def total(self) -> int:
        return self.passed + self.failed + self.errors

    @property
    def all_passed(self) -> bool:
        return self.exit_code == 0 and self.failed == 0 and self.errors == 0 and self.passed > 0


class ValidationResult(BaseModel):
    """
    Décision du Validation Agent pour un RepairPatch (K3.1).
    Un patch n'est ACCEPTED que si le test de reproduction passe du ROUGE au VERT
    et qu'aucun test initialement réussi n'est cassé (CdC §1 et §8).
    """
    defect_id            : str
    patch_id             : str
    verdict              : ValidationVerdict
    # K3.3 — Test de reproduction : ROUGE avant patch, VERT après
    repro_test_before    : bool = Field(..., description="True si le test de repro PASSE avant le patch (il devrait échouer)")
    repro_test_after     : bool = Field(..., description="True si le test de repro PASSE après le patch")
    # K3.4 — Régressions
    regression_found     : bool
    regressed_tests      : list[str] = Field(default_factory=list, description="Tests réussis avant et cassés après le patch (échec confirmé)")
    flaky_tests          : list[str] = Field(default_factory=list, description="Tests en échec puis réussis à la relance : instables, non comptés comme régression")
    tests_passed_before  : int
    tests_failed_before  : int = 0
    tests_passed_after   : int
    tests_failed_after   : int
    # Méta
    iteration            : int = Field(default=1, ge=1, description="Itération de réparation (bornée par l'orchestrateur)")
    duration_seconds     : float
    sandbox_mode         : str = Field(default="docker", description="docker | local")
    sandbox_image        : str = Field(default="", description="Image utilisée, ex: sandbox-python:3.12")
    reason               : str = Field(default="", description="Explication lisible du verdict")
    error_output         : str | None = Field(None, description="Traces pytest utiles en cas d'échec")
    regression_scope     : str = Field(default="full", description="full | scoped | none : étendue de la vérification des régressions")

# RAG Dynamique

class RepairExperience(BaseModel):
    """
    US07 (A4.1) — Expérience de correction mémorisée par le RAG dynamique.
    Seules les corrections CERTIFIÉES par US06 (ACCEPTED, repro rouge -> vert,
    aucune régression) deviennent des expériences (Anti-Piège 3).
    """
    experience_id      : str = Field(..., description="ID déterministe (EXP-<hash>) : une même correction n'est stockée qu'une fois")
    # Le défaut
    language           : str = Field(default="python")
    defect_type        : DefectType
    linter_rule        : str | None = Field(None, description="Règle linter d'origine (ex: F821)")
    cwe_id             : str | None = None
    defect_description : str = Field(default="", description="Description du défaut détecté (US03)")
    root_cause         : str = Field(..., description="Cause racine (US04)")
    file_path          : str = Field(default="", description="Fichier corrigé, relatif au dépôt")
    # La correction (diff minimal)
    search_block       : str
    replace_block      : str
    unified_diff       : str = Field(default="", description="Diff unifié du correctif")
    explanation        : str = Field(default="")
    strategy           : str = Field(default="minimal_replace")
    # La preuve (US06)
    repro_test_code    : str = Field(..., description="Test de reproduction validé : rouge avant, vert après")
    verdict            : ValidationVerdict
    tests_passed_after : int = Field(default=0, ge=0)
    # Méta
    repo_url           : str = Field(default="")
    model_used         : str = Field(default="unknown")
    validation_count   : int = Field(default=1, ge=1, description="Nombre de validations ACCEPTED de cette même correction")
    created_at         : datetime = Field(default_factory=datetime.now)

    def to_rag_text(self) -> str:
        """Texte indexé (embedding) : décrit le défaut, puis la correction validée."""
        return (
            f"Langage: {self.language}\n"
            f"Type: {self.defect_type.value}"
            + (f" | Règle: {self.linter_rule}" if self.linter_rule else "")
            + (f" | {self.cwe_id}" if self.cwe_id else "")
            + f"\nDéfaut: {self.defect_description}\n"
            f"Cause racine: {self.root_cause}\n"
            f"Code erroné:\n{self.search_block}\n"
            f"Code corrigé:\n{self.replace_block}\n"
            f"Explication: {self.explanation}"
        )

# =============================================================================
# US02 - RAG STATIQUE (Tâche A2.1 - Schéma Base de Connaissances)
# =============================================================================

class BuggyFixedExample(BaseModel):
    """Exemple concret d'un code erroné et de sa version corrigée."""
    description   : str = Field(..., description="Description du cas d'exemple")
    buggy_code    : str = Field(..., description="Extrait de code contenant le bug")
    fixed_code    : str = Field(..., description="Extrait de code après correction")
    explanation   : str | None = Field(None, description="Explication du correctif apporté")


class KnowledgeDocument(BaseModel):
    """
    Schéma officiel d'une fiche de la Base de Connaissances (KB) pour le RAG Statique.
    Conforme aux spécifications de la tâche A2.1.
    """
    doc_id        : str = Field(..., description="Identifiant unique (ex: KB-PY-TYPE-001)")
    language      : str = Field(..., description="Langage ciblé (python, javascript, java, go, universal)")
    defect_type   : DefectType = Field(..., description="Type de défaut catégorisé")
    linter_rule   : str | None = Field(None, description="Règle linter associée (ex: F821, E711, TS2322)")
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
            f"Mots-clés: {', '.join(self.tags)}\n"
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
    linter_rule      : str | None = Field(None, description="Règle linter associée (ex: B006, eqeqeq)")
    description      : str = Field(..., description="Description concise du problème détecté")
    evidence         : str = Field(..., description="Preuve concrète (message d'erreur linter ou déduction LLM)")
    confidence       : float = Field(ge=0.0, le=1.0, description="Score de confiance entre 0.0 et 1.0")
    detection_source : DetectionSource = Field(default=DetectionSource.LINTER, description="Origine du signal")
    rag_context      : str | None = Field(None, description="Connaissance RAG associée pour guider la réparation")
    fixed_version    : str | None = Field(None, description="Bibliothèque vulnérable : version corrigée à installer")
    severity         : Severity | None = Field(None, description="Gravité publiée (bibliothèque vulnérable) ; sinon déduite du type")
    triage_verdict   : str | None = Field(None, description="Vérification IA : REAL (bug confirmé) | NOISE (bruit) | UNSURE")
    triage_reason    : str | None = Field(None, description="Justification du verdict de la vérification IA")


# =============================================================================
# US08 - ORCHESTRATION (Tâche K4.1 : contrats du workflow)
# =============================================================================

class PipelineStage(str, Enum):
    """Étapes du workflow global (graphe d'états de l'orchestrateur)."""
    INGESTION  = "INGESTION"    # US01 : clonage, préflight, profilage
    DETECTION  = "DETECTION"    # US03 : linter + LLM + filtre
    BASELINE   = "BASELINE"     # US06 : dépendances + suite de tests d'origine
    REPAIR     = "REPAIR"       # US04 -> US05 -> US06 -> US07, par défaut, en boucle bornée
    REPORT     = "REPORT"       # rapport final
    DONE       = "DONE"
    FAILED     = "FAILED"


class RepairStep(str, Enum):
    """Étapes de la boucle de réparation d'UN défaut (K4.3)."""
    ANALYZE  = "ANALYZE"    # US04 : RCA
    REPAIR   = "REPAIR"     # US05 : génération du patch
    REVIEW   = "REVIEW"     # US05 : revue automatique
    VALIDATE = "VALIDATE"   # US06 : tests en sandbox
    MEMORIZE = "MEMORIZE"   # US07 : mémorisation (ACCEPTED uniquement)
    RETRY    = "RETRY"      # nouvelle itération avec le retour d'échec
    STOP     = "STOP"


class DefectStatus(str, Enum):
    FIXED      = "FIXED"        # correction prouvée (ACCEPTED)
    AUDIT_ONLY = "AUDIT_ONLY"   # patch proposé mais non prouvé : revue humaine
    FAILED     = "FAILED"       # aucun patch acceptable après toutes les itérations
    SKIPPED    = "SKIPPED"      # non traité (budget de temps épuisé, erreur bloquante)


class PipelineStatus(str, Enum):
    COMPLETED = "COMPLETED"   # toutes les étapes ont tourné
    PARTIAL   = "PARTIAL"     # terminé, mais des défauts n'ont pas pu être traités (timeout, erreurs)
    REJECTED  = "REJECTED"    # dépôt refusé par le préflight
    FAILED    = "FAILED"      # erreur bloquante avant la fin


class RepairAttempt(BaseModel):
    """Une itération Analysis -> Repair -> Review -> Validation pour un défaut."""
    iteration        : int = Field(..., ge=1)
    patch_id         : str | None = None
    review_status    : str | None = None
    verdict          : ValidationVerdict | None = None
    outcome          : str = Field(..., description="Résumé lisible de l'itération")
    retryable        : bool = Field(default=False, description="Un nouvel essai a du sens (échec imputable au patch ou au test)")
    feedback         : str = Field(default="", description="Retour transmis à l'itération suivante (erreur pytest, revue...)")
    model_used       : str = Field(default="")
    duration_seconds : float = 0.0


class DefectOutcome(BaseModel):
    """Résultat final du traitement d'un défaut."""
    defect      : DefectCandidate
    analysis    : DefectAnalysis | None = None
    status      : DefectStatus
    attempts    : list[RepairAttempt] = Field(default_factory=list)
    final_patch : RepairPatch | None = None
    validation  : ValidationResult | None = None
    experience_id : str | None = Field(None, description="Expérience mémorisée par le RAG dynamique (US07)")
    reason      : str = Field(default="")


class PipelineReport(BaseModel):
    """Rapport final produit par l'orchestrateur (contrat de sortie du système)."""
    run_id            : str
    repo_url          : str
    commit_hash       : str = ""
    language          : str = ""
    status            : PipelineStatus
    stage_reached     : PipelineStage
    started_at        : datetime
    finished_at       : datetime | None = None
    duration_seconds  : float = 0.0
    stage_durations   : dict[str, float] = Field(default_factory=dict)
    max_iterations    : int = 3
    defects_detected  : int = 0
    baseline_passed   : int | None = None
    baseline_failed   : int | None = None
    diagnostics       : list[str] = Field(default_factory=list, description="Constats du pré-diagnostic du dépôt (tests absents, venv commité...)")
    baseline_failures : list[str] = Field(default_factory=list, description="Tests DÉJÀ en échec avant toute modification (20 max)")
    python_info       : str = ""
    llm_usage         : dict = Field(default_factory=dict)   # appels, tokens, latence par tâche et par modèle
    outcomes          : list[DefectOutcome] = Field(default_factory=list)
    errors            : list[str] = Field(default_factory=list)
    message           : str = ""

    def count(self, status: DefectStatus) -> int:
        return sum(1 for o in self.outcomes if o.status == status)

    @property
    def total_attempts(self) -> int:
        return sum(len(o.attempts) for o in self.outcomes)
