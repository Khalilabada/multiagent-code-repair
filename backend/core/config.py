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

    # Sandbox & Tests
    INSTALL_TIMEOUT      : int = 60
    TEST_TIMEOUT         : int = 30
    MAX_REPAIR_ITERATIONS: int = 3

    # Dossiers temporaires
    WORKSPACE_DIR: str = "workspace_temp"

    class Config:
        env_file = ".env"

settings = Settings()