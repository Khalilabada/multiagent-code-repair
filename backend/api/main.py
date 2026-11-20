# backend/api/main.py
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import uuid
import uvicorn

app = FastAPI(
    title       = "Multiagent Code Repair System",
    version     = "1.0.0",
    description = "Systeme intelligent multi-agent de correction de defauts logiciels",
    docs_url    = "/docs",
    redoc_url   = "/redoc"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins     = ["http://localhost:5173", "http://localhost:3000"],
    allow_credentials = True,
    allow_methods     = ["*"],
    allow_headers     = ["*"],
)

class AnalyzeRequest(BaseModel):
    repo_url   : str
    branch     : Optional[str] = "main"
    max_defects: Optional[int] = 10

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
    job_id = str(uuid.uuid4())[:8]
    return {
        "job_id" : job_id,
        "status" : "started",
        "message": f"Analyse de {request.repo_url} demarree"
    }

@app.get("/status/{job_id}")
def get_status(job_id: str):
    return {
        "job_id"  : job_id,
        "status"  : "in_progress",
        "step"    : "Detection Agent en cours...",
        "progress": 30
    }

@app.get("/results/{job_id}")
def get_results(job_id: str):
    return {
        "job_id"       : job_id,
        "status"       : "completed",
        "defects_found": 0,
        "patches"      : []
    }

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
