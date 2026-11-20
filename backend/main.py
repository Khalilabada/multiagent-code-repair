# backend/main.py
# Point d entree principal FastAPI - Lance depuis backend/

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import uuid
import uvicorn

# ======================================
# APPLICATION
# ======================================

app = FastAPI(
    title       = "Multiagent Code Repair System",
    version     = "1.0.0",
    description = "Systeme intelligent multi-agent de correction de defauts logiciels",
    docs_url    = "/docs",
    redoc_url   = "/redoc"
)

# ======================================
# CORS (pour React sur port 5173)
# ======================================

app.add_middleware(
    CORSMiddleware,
    allow_origins     = ["http://localhost:5173", "http://localhost:3000"],
    allow_credentials = True,
    allow_methods     = ["*"],
    allow_headers     = ["*"],
)

# ======================================
# MODELES DE REQUETES
# ======================================

class AnalyzeRequest(BaseModel):
    repo_url   : str
    branch     : Optional[str] = "main"
    max_defects: Optional[int] = 10

# ======================================
# ROUTES
# ======================================

@app.get("/")
def root():
    return {
        "app"    : "Multiagent Code Repair System",
        "version": "1.0.0",
        "status" : "running",
        "docs"   : "http://localhost:8000/docs"
    }

@app.get("/health")
def health_check():
    return {"status": "healthy"}

@app.post("/analyze")
def analyze_repository(request: AnalyzeRequest):
    # TODO K4.x : Brancher l Orchestrateur
    job_id = str(uuid.uuid4())[:8]
    return {
        "job_id" : job_id,
        "status" : "started",
        "message": f"Analyse de {request.repo_url} demarree"
    }

@app.get("/status/{job_id}")
def get_status(job_id: str):
    # TODO K4.x : Brancher le suivi de l Orchestrateur
    return {
        "job_id"  : job_id,
        "status"  : "in_progress",
        "step"    : "Detection Agent en cours...",
        "progress": 30
    }

@app.get("/results/{job_id}")
def get_results(job_id: str):
    # TODO F1.x : Retourner le rapport final
    return {
        "job_id"       : job_id,
        "status"       : "completed",
        "defects_found": 0,
        "patches"      : []
    }

# ======================================
# LANCEMENT DIRECT
# ======================================

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
