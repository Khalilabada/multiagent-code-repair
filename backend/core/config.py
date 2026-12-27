from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):

    # Projet
    APP_NAME   : str  = "Multiagent Code Repair System"
    APP_VERSION: str  = "1.0.0"
    DEBUG      : bool = False   # True : tracebacks détaillés dans les rapports (dev uniquement)

    # LLM Local (Ollama)
    OLLAMA_BASE_URL   : str = "http://localhost:11434"
    OLLAMA_MODEL_LIGHT: str = "qwen2.5-coder:7b"
    OLLAMA_EMBED_MODEL: str = "nomic-embed-text"
    OLLAMA_NUM_CTX    : int = 8192   # fenetre de contexte demandee (0 = defaut du modele, souvent 32k : gourmand en RAM/VRAM)
    OLLAMA_KEEP_ALIVE : str = "30m"  # garde le modele en memoire entre deux appels (un rechargement coute 11 a 15 s)

    # LLM Cloud (OpenRouter)
    OPENROUTER_API_KEY : str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    OPENROUTER_MODEL   : str = ""  # nom du modèle OpenRouter à utiliser (vide = fournisseur désactivé)

    # Fournisseurs gratuits préconfigurés : renseigner uniquement la clé pour activer.
    # Ordre d'essai : Gemini, Groq (2 modèles), Mistral, NVIDIA, OpenRouter (:free).
    GEMINI_API_KEY : str = ""
    GEMINI_MODEL   : str = "gemini-3.5-flash-lite"
    GEMINI_MODEL2  : str = "gemini-3-flash-preview"   # quota distinct du premier
    GROQ_API_KEY   : str = ""
    GROQ_MODEL     : str = "openai/gpt-oss-120b"
    GROQ_MODEL2    : str = "qwen/qwen3.8-27b"   # quota Groq distinct (limites par modèle)
    MISTRAL_API_KEY: str = ""
    MISTRAL_MODEL  : str = "mistral-small-latest"
    NVIDIA_API_KEY : str = ""
    NVIDIA_MODEL   : str = "meta/llama-3.3-70b-instruct"
    OPENROUTER_FREE_API_KEY: str = ""
    OPENROUTER_FREE_MODEL  : str = ""   # obligatoire : un modèle dont le nom finit par :free

    # Fournisseurs cloud de secours (API compatibles OpenAI), essayés dans l'ordre
    # si le principal est épuisé (quota / 429). Laisser la clé vide pour désactiver.
    CLOUD2_API_KEY : str = ""
    CLOUD2_BASE_URL: str = ""
    CLOUD2_MODEL   : str = ""
    CLOUD3_API_KEY : str = ""
    CLOUD3_BASE_URL: str = ""
    CLOUD3_MODEL   : str = ""
    CLOUD4_API_KEY : str = ""      # ex. un 2e compte du même fournisseur : quota gratuit distinct
    CLOUD4_BASE_URL: str = ""
    CLOUD4_MODEL   : str = ""
    CLOUD5_API_KEY : str = ""
    CLOUD5_BASE_URL: str = ""
    CLOUD5_MODEL   : str = ""
    CLOUD6_API_KEY : str = ""
    CLOUD6_BASE_URL: str = ""
    CLOUD6_MODEL   : str = ""
    CLOUD7_API_KEY : str = ""
    CLOUD7_BASE_URL: str = ""
    CLOUD7_MODEL   : str = ""
    CLOUD8_API_KEY : str = ""
    CLOUD8_BASE_URL: str = ""
    CLOUD8_MODEL   : str = ""
    CLOUD9_API_KEY : str = ""
    CLOUD9_BASE_URL: str = ""
    CLOUD9_MODEL   : str = ""
    CLOUD_COOLDOWN : int = 60   # secondes pendant lesquelles un fournisseur épuisé est évité

    # IA frugale : Model Router (US10)
    # quality    : cloud d'abord, local en secours (comportement historique)
    # frugal     : taches simples en LOCAL d'abord (0 token cloud), taches complexes en cloud
    # local_only : jamais de cloud (confidentialite / hors ligne) ; cloud_only : jamais de local
    ROUTING_POLICY          : str   = "quality"
    CLOUD_PRICE_IN_PER_M    : float = 0.0    # $ payes par million de tokens d'entree (0 = paliers gratuits)
    CLOUD_PRICE_OUT_PER_M   : float = 0.0
    REFERENCE_PRICE_IN_PER_M : float = 3.0   # prix de reference d'un modele cloud payant (comparaison T2.2)
    REFERENCE_PRICE_OUT_PER_M: float = 15.0

    # ChromaDB
    CHROMA_PERSIST_DIR       : str = ".chroma"
    CHROMA_STATIC_COLLECTION : str = "static_knowledge_base"
    CHROMA_DYNAMIC_COLLECTION: str = "dynamic_repair_memory"

    # RAG dynamique (US07)
    DYNAMIC_RAG_ENABLED     : bool  = True   # False pour l'étude d'ablation (F1.4)
    DYNAMIC_RAG_TOP_K       : int   = 2      # expériences injectées dans le prompt de réparation
    DYNAMIC_RAG_MAX_DISTANCE: float = 1.0    # distance L2 max (embeddings normalisés : 1.0 ~ similarité cosinus 0.5)

    # Sandbox & Tests (US06)
    NO_TESTS_INSTALL_TIMEOUT: int = 120  # plafond d'installation quand le dépôt n'a aucun test (s)
    INSTALL_TIMEOUT      : int = 900   # installation des dépendances du dépôt (s) ; mesuré : 33 Mo = 10 min à 56 Ko/s
    TEST_TIMEOUT         : int = 30    # timeout strict PAR test (pytest-timeout)
    SUITE_TIMEOUT        : int = 600   # timeout global d'une exécution pytest (s)
    SCOPED_SUITE_THRESHOLD: int = 120  # au-delà (baseline), validation ciblée sur les tests liés au module
    BASELINE_TIMEOUT     : int = 120   # plafond de la suite d'origine (s) ; au-delà : validation ciblée
    RAG_IN_DETECTION     : bool = False  # le RAG statique n'alimente pas la détection (aucun gain mesuré, fausses alertes)
    RAG_ENABLED          : bool = True  # False = aucun contexte RAG statique (mesure « sans RAG »)
    TDD_FIRST            : bool = True  # génère et vérifie ROUGE le test AVANT le patch
    TDD_MAX_TEST_TRIES   : int = 3      # essais de génération du test rouge par défaut
    EXCLUDE_EXAMPLES     : bool = True   # ignore examples/, docs/, demo/... : du code d'illustration, rarement testé
    SCOPED_TIMEOUT       : int = 240   # timeout de la suite ciblée (s)
    MAX_REPAIR_ITERATIONS: int = 3     # boucle Analysis/Repair/Validation par défaut (Anti-Piège 4)
    SANDBOX_MODE         : str = "docker"   # docker (isolé, CdC §12) | local (dev uniquement)
    SANDBOX_MEMORY       : str = "1g"
    SANDBOX_CPUS         : str = "1"

    # Orchestration (US08)
    CLONE_TIMEOUT   : int = 300    # clonage Git (s)
    MAX_REPO_FILES  : int = 30000  # préflight : au-delà, dépôt refusé (venv, node_modules, .git exclus) ; 0 = sans limite
    MAX_REPO_MB     : int = 500    # idem, taille totale en Mo ; 0 = sans limite
    PIPELINE_TIMEOUT: int = 3600   # budget global d'une exécution (s) ; au-delà, défauts restants SKIPPED
    PRESELECT_MAX   : int = 0      # défauts présélectionnés au point de contrôle humain ; 0 = auto (2 × REPAIR_WORKERS)
    MAX_DEFECTS     : int = 10     # défauts traités par exécution (les plus prioritaires) ; 0 = tous
    MAX_LLM_FILES   : int = 0      # fichiers envoyés au détecteur LLM ; 0 = tous
    LLM_CHUNK_CHARS : int = 6000   # taille max d'un morceau de fichier envoyé au détecteur LLM
    LLM_DETECT_WORKERS: int = 3          # appels LLM de détection simultanés (1 = séquentiel)
    REPAIR_WORKERS: int = 3              # défauts réparés simultanément (1 = séquentiel ; chaque validation a sa copie isolée)
    LLM_MAX_CHUNKS_PER_FILE: int = 0   # plafond par fichier, les plus risqués d'abord (0 = aucun : seul le budget global compte)
    LLM_DETECT_UNIT_CHARS: int = 3000  # Python : morceaux alignés sur les fonctions (un bug ne se dilue pas dans 6 000 car.)
    LLM_MAX_DETECT_CALLS: int = 120    # appels de détection par dépôt, aux morceaux les plus risqués (0 = illimité). Mesuré sur 4 vrais bugs (~100 morceaux par dépôt) : 40 appels -> bug lu 1/4, 60 -> 2/4, 80 -> 3/4 ; à 40 le benchmark réel tombait à 0/4
    # Détection : modèles essayés en PREMIER (mesuré sur 4 vrais bugs montrés fonction par fonction : gpt-oss-120b 4/4,
    # gemini flash-lite 2/4, qwen 27B 0 à 1/4). Le routeur adaptatif favorisait le plus rapide, qui répondait « rien ».
    OLLAMA_DETECT_MODEL: str = "qwen2.5-coder:7b"   # secours local de la détection (vide = OLLAMA_MODEL_LIGHT)
    DETECT_RAG_LOCALIZE: bool = False  # RAG de localisation : mesuré sans effet (bug lu 1/4, 2/4, 3/4 avec ou sans) et 2 à 3 fois plus lent : désactivé
    DETECT_CACHE: bool = True          # réutilise la réponse du LLM pour un morceau de code identique (relances, benchmark)
    DETECT_CACHE_DAYS: int = 14        # durée de vie d'une réponse en cache
    REPAIR_INTENT_CONTEXT: bool = True  # le réparateur voit docstring, fonction entière, appels et tests existants
    DETECT_MAX_WAIT: float = 30       # s : un modèle préféré limité par minute est attendu (au-delà : quota du jour, on passe)
    DETECT_BUDGET: int = 300           # s : durée max de la détection IA (0 = illimitée) ; au-delà, le rapport dit ce qui n'a pas été lu
    REPAIR_DEFECT_BUDGET: int = 300    # s : pas de nouvel essai pour un défaut au-delà (0 = illimité). Mesuré : jusqu'à 10 min pour un faux défaut
    QUOTA_RESERVE: int = 30            # demandes du jour gardées pour la réparation chez un fournisseur qui les annonce (Groq : 100 par jour)
    DETECT_WAIT_ROUNDS: int = 3        # nombre d'attentes successives par appel de détection
    DETECT_PREFERRED_MODELS: str = "gpt-oss-120b,gemini-3.5-flash-lite"
    # Relecture des morceaux les plus risqués par des modèles plus forts mais lents (25 à 60 s) et limités à 5 appels/min,
    # avec les clés Gemini déjà configurées. Mesuré sur 4 vrais bugs : gemini-4-helium 4/4 (8 réponses sur 8),
    # gemini-3.5-flash 3/4, contre 2/4 pour les modèles rapides. Vide = désactivé.
    # nemotron (OpenRouter, gratuit) prend le relais quand le quota Gemini du jour est épuisé.
    DETECT_STRONG_MODELS: str = "gemini-4-helium,nvidia/nemotron-3-ultra-550b-a55b:free"
    # Juge du tri, réservé : la lecture épuisait son quota du jour. Mesuré sur 12 vrais bugs : 12 gardés, et 11 plaintes
    # sur 12 écartées une fois le code réparé (flash-lite : 4 gardés). Vide = le « bruit » des modèles rapides devient un doute.
    TRIAGE_STRONG_MODELS: str = "gemini-3.5-flash"
    # Attente maximale des modèles forts, une fois pour la lecture et une fois pour le tri (s) ; les appels en cours sont abandonnés.
    # Mesuré : 159 appels sur 164 sans réponse dans 6 analyses ; limiter seulement les NOUVEAUX appels laissait attendre 150 s.
    STRONG_BUDGET: int = 60
    TRIAGE_ENABLED          : bool = True   # vérification « vrai bug ? » par le LLM avant de choisir les défauts à réparer
    MYPY_ENABLED            : bool = True   # passe de typage mypy en plus de Ruff (bugs None, noms inconnus)
    MYPY_TIMEOUT            : int  = 120
    SLOW_MODELS             : str  = "gemini-3-flash-preview,nemotron"   # essayés en dernier (mesuré : 72 % d'échecs ; 49 s par appel)
    ROUTER_ADAPTIVE         : bool = True   # essaie d'abord le fournisseur LLM le plus rapide et le plus fiable (mesuré)
    SEMGREP_ENABLED         : bool = True   # règles Semgrep locales (analyzer/semgrep_rules.yml)
    SEMGREP_TIMEOUT         : int  = 120
    DEPS_AUDIT              : bool = True   # bibliothèques vulnérables : nom et version envoyés à osv.dev (false = rien n'est envoyé)
    TRIAGE_MAX_CANDIDATES   : int  = 40     # candidats vérifiés (les mieux classés hors hygiène)
    TRIAGE_BATCH            : int  = 8      # candidats par appel LLM

    # API web (US11)
    API_ALLOWED_HOSTS       : str  = "github.com,gitlab.com"   # hotes git autorises pour /analyze
    API_ALLOW_LOCAL_PATHS   : bool = False   # dev uniquement : accepter un chemin local comme depot
    API_MAX_CONCURRENT_JOBS : int  = 1       # analyses simultanees (protege Docker et les quotas LLM)
    CLONE_WITH_TOKEN: bool = False      # cloner les dépôts PRIVÉS avec GITHUB_TOKEN (tout utilisateur de l'API y aurait accès)
    GITHUB_TOKEN: str = ""               # jeton pour créer une Pull Request (portée repo) ; vide = fonction désactivée
    API_KEY                 : str  = ""      # si renseignée, POST /analyze exige l'en-tête X-API-Key (coût LLM/Docker)
    API_MAX_JOBS_KEPT       : int  = 50      # historique en memoire
    JOBS_DIR                : str  = "jobs_data"   # résultats et décisions conservés sur disque ("" = désactivé)
    REVIEW_TIMEOUT          : int  = 900     # attente max de la sélection humaine (s) ; au-delà : présélection automatique
    API_CORS_ORIGINS        : str  = "http://localhost:5173,http://localhost:3000"

    # Dossiers temporaires
    WORKSPACE_DIR: str = "workspace_temp"

    # une variable inconnue dans .env ne doit pas faire planter l'application
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()