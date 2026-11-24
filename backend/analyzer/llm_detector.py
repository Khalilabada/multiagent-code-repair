"""
backend/analyzer/llm_detector.py
Tâche A3.3 : Détection de défauts assistée par LLM et enrichie par le RAG statique.
Supporte à la fois Ollama (local) et OpenRouter/OpenAI (cloud via .env).
Responsable : Azza Jaziri & Khalil Ben Abada
"""

import sys
import json
import re
from pathlib import Path
from typing import Optional
import httpx

# Ajouter backend au path pour importer core, rag et analyzer
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from core.schemas import DefectCandidate, DefectType, DetectionSource
from rag.retriever import StaticRAGRetriever


class LLMDetector:
    """
    Détecteur de défauts intelligent exploitant un LLM configuré dans .env
    (soit en local via Ollama, soit dans le cloud via OpenRouter/OpenAI).
    """

    def __init__(self, retriever: Optional[StaticRAGRetriever] = None):
        self.retriever = retriever or StaticRAGRetriever()

        # Détection du mode selon les variables d'environnement (.env)
        self.use_cloud = bool(settings.OPENROUTER_API_KEY and settings.OPENROUTER_API_KEY.strip())

        if self.use_cloud:
            self.api_url = f"{settings.OPENROUTER_BASE_URL}/chat/completions"
            self.model = settings.OPENROUTER_MODEL
            self.api_key = settings.OPENROUTER_API_KEY
        else:
            self.api_url = f"{settings.OLLAMA_BASE_URL}/api/chat"
            self.model = settings.OLLAMA_MODEL_LIGHT
            self.api_key = None

    def detect_in_code(
        self,
        file_path: str,
        code: str,
        language: str = "python",
        static_signals: Optional[list[DefectCandidate]] = None
    ) -> list[DefectCandidate]:
        """
        Analyse un fichier de code pour détecter les défauts sémantiques et logiques.
        """
        # 1. Récupération du contexte RAG (A2.4)
        rag_query = f"Bugs et erreurs courantes dans du code {language} :\n{code[:300]}"
        retrieved_docs = self.retriever.retrieve(query=rag_query, language=language, n_results=2)
        rag_context = self.retriever.format_context_for_prompt(retrieved_docs)

        # 2. Construction du prompt
        prompt = self._build_detection_prompt(
            file_path=file_path,
            code=code,
            language=language,
            static_signals=static_signals or [],
            rag_context=rag_context
        )

        # 3. Appel du modèle LLM
        raw_response = self._call_llm(prompt)
        if not raw_response:
            return []

        # 4. Conversion de la réponse JSON en objets DefectCandidate
        return self._parse_llm_response(
            raw_response=raw_response,
            file_path=file_path,
            language=language,
            rag_context=rag_context
        )

    def _build_detection_prompt(
        self,
        file_path: str,
        code: str,
        language: str,
        static_signals: list[DefectCandidate],
        rag_context: str
    ) -> str:
        signals_summary = ""
        if static_signals:
            signals_summary = "Signaux détectés par l'analyseur statique préliminaire :\n"
            for s in static_signals:
                signals_summary += f"- Ligne {s.line_start}: [{s.linter_rule}] {s.description}\n"
        else:
            signals_summary = "Aucun signal statique préliminaire."

        return f"""Tu es un expert mondial en ingénierie logicielle et détection de défauts (APR).
Analyse le code suivant pour identifier les anomalies logiques, de sécurité ou d'exécution.

FICHIER : {file_path}
LANGAGE : {language}

CONNAISSANCES DE RÉFÉRENCE (RAG) :
{rag_context}

{signals_summary}

CODE SOURCE :
```
{code}
```

INSTRUCTIONS :
Réponds UNIQUEMENT avec un tableau JSON valide (sans aucun texte d'accompagnement) :
[
  {{
    "line_start": <int>,
    "line_end": <int>,
    "code_snippet": "<extrait exact>",
    "defect_type": "LOGIC_ERROR" | "RUNTIME_ERROR" | "RESOURCE_LEAK" | "SECURITY" | "TYPE_ERROR" | "STYLE_VIOLATION",
    "description": "<explication courte et précise>",
    "evidence": "<preuve technique>",
    "confidence": <float entre 0.5 et 1.0>
  }}
]

Si aucun défaut avéré n'est présent, réponds : [].
"""

    def _call_llm(self, prompt: str) -> Optional[str]:
        """
        Architecture Haute Disponibilité (Failover) :
        1. Tente l'API Cloud en priorité (Groq / OpenRouter) si la clé est fournie.
        2. Si l'API échoue (quota, 404, pas d'internet), bascule automatiquement sur Ollama local.
        3. Si Ollama est éteint, gère l'échec sans interrompre le système.
        """
        # --- ÉTAPE 1 : Tentative Cloud prioritaire ---
        if self.use_cloud:
            try:
                with httpx.Client(timeout=15.0) as client:
                    headers = {
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "http://localhost:8000",
                        "X-Title": "Multiagent Code Repair"
                    }
                    payload = {
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": "Tu réponds uniquement en JSON strict sans markdown."},
                            {"role": "user", "content": prompt}
                        ],
                        "temperature": 0.1
                    }
                    res = client.post(self.api_url, headers=headers, json=payload)
                    if res.status_code == 200:
                        return res.json()["choices"][0]["message"]["content"]
                    else:
                        print(f"⚠️ API Cloud non disponible ({res.status_code}). Bascule automatique vers Ollama local...")
            except Exception as e:
                print(f"⚠️ Échec connexion Cloud ({e}). Bascule automatique vers Ollama local...")

        # --- ÉTAPE 2 : Fallback automatique vers Ollama local ---
        try:
            with httpx.Client(timeout=45.0) as client:
                ollama_url = f"{settings.OLLAMA_BASE_URL}/api/chat"
                payload = {
                    "model": settings.OLLAMA_MODEL_LIGHT,
                    "messages": [
                        {"role": "system", "content": "Tu réponds uniquement en JSON strict."},
                        {"role": "user", "content": prompt}
                    ],
                    "stream": False,
                    "options": {"temperature": 0.1}
                }
                res = client.post(ollama_url, json=payload)
                if res.status_code == 200:
                    print(f"🟢 [Secours] Réponse générée avec succès par Ollama local ({settings.OLLAMA_MODEL_LIGHT}) !")
                    return res.json().get("message", {}).get("content", "")
        except Exception:
            pass

        return None

    def _parse_llm_response(
        self,
        raw_response: str,
        file_path: str,
        language: str,
        rag_context: str
    ) -> list[DefectCandidate]:
        candidates: list[DefectCandidate] = []
        try:
            match = re.search(r"\[.*\]", raw_response, re.DOTALL)
            if not match:
                return []

            items = json.loads(match.group(0))
            valid_types = {e.value for e in DefectType}

            for idx, item in enumerate(items, start=1):
                raw_type = item.get("defect_type", "LOGIC_ERROR")
                d_type = DefectType(raw_type) if raw_type in valid_types else DefectType.LOGIC_ERROR

                candidates.append(
                    DefectCandidate(
                        id=f"DEF-LLM-{idx:03d}",
                        language=language,
                        file_path=file_path,
                        line_start=max(1, int(item.get("line_start", 1))),
                        line_end=max(1, int(item.get("line_end", item.get("line_start", 1)))),
                        code_snippet=item.get("code_snippet", "N/A"),
                        defect_type=d_type,
                        linter_rule="LLM_DETECT",
                        description=item.get("description", "Anomalie logique détectée par LLM"),
                        evidence=item.get("evidence", "Raisonnement sémantique LLM"),
                        confidence=min(1.0, max(0.0, float(item.get("confidence", 0.85)))),
                        detection_source=DetectionSource.LLM,
                        rag_context=rag_context[:300]
                    )
                )
        except Exception:
            pass

        return candidates


# =============================================================================
# POINT D'ENTRÉE — TEST DIRECT A3.3
# =============================================================================
if __name__ == "__main__":
    detector = LLMDetector()

    print("=" * 65)
    print(" 🤖 TEST DU DÉTECTEUR ASSISTÉ PAR LLM ET RAG (A3.3)")
    print("=" * 65)
    mode_label = f"Cloud ({detector.model})" if detector.use_cloud else f"Ollama Local ({detector.model})"
    print(f" ⚙️ Mode LLM actif : {mode_label}")
    print("-" * 65)

    TEST_CODE = """
def calculate_discount(price, customer_age):
    if customer_age < 18:
        discount = 0.20
    elif customer_age > 60:
        discount = 0.30
    
    # Bug : si 18 <= customer_age <= 60, discount n'est pas défini !
    return price * (1 - discount)
"""

    print(" 🔍 Analyse sémantique en cours...")
    candidates = detector.detect_in_code(
        file_path="pricing.py",
        code=TEST_CODE,
        language="python"
    )

    if candidates:
        print(f"\n ✅ Succès : {len(candidates)} défaut(s) détecté(s) !")
        for c in candidates:
            print(f" • [{c.defect_type.value}] {c.id} (Lignes {c.line_start}-{c.line_end})")
            print(f"   Description : {c.description}")
            print(f"   Confiance   : {c.confidence * 100:.0f}%")
    else:
        print("\n ℹ️ Note : Le service LLM n'est pas actif actuellement (fallback gracieux vérifié).")
        print("    Configurez votre clé dans .env ou lancez Ollama pour activer la détection sémantique.")

    print("=" * 65)
