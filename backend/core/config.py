from pydantic_settings import BaseSettings

class Settings(BaseSettings):

    # Projet
    APP_NAME   : str  = "Multiagent Code Repair System"
    APP_VERSION: str  = "1.0.0"
    DEBUG      : bool = True

    # LLM Local (Ollama)
    OLLAMA_BASE_URL   : str = "http://localhost:11434"
    OLLAMA_MODEL_LIGHT: str = "qwen2.5-coder:7b"
    OLLAMA_EMBED_MODEL: str = "nomic-embed-text"

    # LLM Cloud (OpenRouter)
    OPENROUTER_API_KEY : str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    OPENROUTER_MODEL   : str = "nom du model"  # Remplacez par le nom du modèle que vous souhaitez utiliser 

    # ChromaDB
    CHROMA_PERSIST_DIR       : str = ".chroma"
    CHROMA_STATIC_COLLECTION : str = "static_knowledge_base"
    CHROMA_DYNAMIC_COLLECTION: str = "dynamic_repair_memory"

    # RAG dynamique (US07)
    DYNAMIC_RAG_ENABLED     : bool  = True   # False pour l'étude d'ablation (F1.4)
    DYNAMIC_RAG_TOP_K       : int   = 2      # expériences injectées dans le prompt de réparation
    DYNAMIC_RAG_MAX_DISTANCE: float = 1.0    # distance L2 max (embeddings normalisés : 1.0 ~ similarité cosinus 0.5)

    # Sandbox & Tests (US06)
    INSTALL_TIMEOUT      : int = 300   # installation des dépendances du dépôt (s)
    TEST_TIMEOUT         : int = 30    # timeout strict PAR test (pytest-timeout)
    SUITE_TIMEOUT        : int = 600   # timeout global d'une exécution pytest (s)
    MAX_REPAIR_ITERATIONS: int = 3     # boucle Analysis/Repair/Validation par défaut (Anti-Piège 4)
    SANDBOX_MODE         : str = "docker"   # docker (isolé, CdC §12) | local (dev uniquement)
    SANDBOX_MEMORY       : str = "1g"
    SANDBOX_CPUS         : str = "1"

    # Orchestration (US08)
    PIPELINE_TIMEOUT: int = 3600   # budget global d'une exécution (s) ; au-delà, défauts restants SKIPPED
    MAX_DEFECTS     : int = 10     # défauts traités par exécution (les plus prioritaires) ; 0 = tous
    MAX_LLM_FILES   : int = 0      # fichiers envoyés au détecteur LLM ; 0 = tous

    # Dossiers temporaires
    WORKSPACE_DIR: str = "workspace_temp"

    class Config:
        env_file = ".env"

settings = Settings()