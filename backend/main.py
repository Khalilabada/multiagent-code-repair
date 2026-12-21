# backend/main.py
# Point d'entree FastAPI, a lancer depuis backend/ :  uvicorn main:app --reload --port 8000

import sys
import contextlib

# Console Windows (cp1252) : un emoji dans un print ne doit jamais faire planter le pipeline
for _stream in (sys.stdout, sys.stderr):
    with contextlib.suppress(AttributeError, ValueError):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import uvicorn  # noqa: E402 (après la reconfiguration UTF-8 de la console)

from api.app import create_app  # noqa: E402

app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
