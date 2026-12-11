# backend/main.py
# Point d'entree FastAPI, a lancer depuis backend/ :  uvicorn main:app --reload --port 8000

import uvicorn

from api.app import create_app

app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
