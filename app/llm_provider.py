"""Provider LLM per estrazione metadati e completamento chat (Local e Gemini)."""

import asyncio
import base64
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from app.config import CATEGORIES, Settings
from app.extractor import should_exclude
from app.models import DocumentExtraction

logger = logging.getLogger(__name__)


class LLMProvider:
    """Gestore interazioni LLM compatibile sia con server locale che con Google Gemini."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._custom_client = client
        self._shared_client: httpx.AsyncClient | None = None
        self._gemini_lock = asyncio.Lock()
        self._last_gemini_call: float = 0.0

    def _get_client(self) -> httpx.AsyncClient:
        """Restituisce il client HTTP configurato o un client persistente riutilizzabile."""
        if self._custom_client is not None:
            return self._custom_client
        if self._shared_client is None or self._shared_client.is_closed:
            self._shared_client = httpx.AsyncClient(timeout=90.0)
        return self._shared_client

    async def chat_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        """Esegue una chiamata di completamento chat verso il provider configurato."""
        if self.settings.llm_provider == "local":
            return await self._call_local(
                system_prompt, user_prompt, json_mode, json_schema=json_schema
            )
        elif self.settings.llm_provider == "gemini":
            return await self._call_gemini(system_prompt, user_prompt, json_mode)
        else:
            raise ValueError(f"Provider LLM non supportato: {self.settings.llm_provider}")

    async def _call_local(
        self,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        """Invia richiesta a server compatibile OpenAI (llama-server, vLLM, Ollama)."""
        url = f"{self.settings.local_llm_url.rstrip('/')}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.settings.local_llm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if json_mode or json_schema is not None:
            payload["max_tokens"] = 300
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "document_extraction",
                    "strict": False,
                    "schema": json_schema,
                },
            }
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}

        client = self._get_client()
        resp = await client.post(url, json=payload)
        if resp.status_code in (400, 422) and json_schema is not None:
            # Fallback a json_object se il server non supporta json_schema
            payload["response_format"] = {"type": "json_object"}
            resp = await client.post(url, json=payload)

        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    async def _call_gemini(
        self,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool,
        image_bytes: bytes | None = None,
        image_mime: str = "image/png",
    ) -> str:
        """Invia richiesta a Google Generative Language API (Gemini) con throttling e backoff."""
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent?key={self.settings.gemini_api_key}"
        )
        parts: list[dict[str, Any]] = [{"text": user_prompt}]
        if image_bytes:
            parts.append(
                {
                    "inlineData": {
                        "mimeType": image_mime,
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    }
                }
            )

        payload: dict[str, Any] = {
            "contents": [{"parts": parts}],
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "generationConfig": {
                "temperature": 0.1,
            },
        }
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"

        client = self._get_client()
        max_attempts = 4
        for attempt in range(max_attempts):
            if self._custom_client is None:
                async with self._gemini_lock:
                    now = time.monotonic()
                    elapsed = now - self._last_gemini_call
                    if elapsed < 4.0:
                        await asyncio.sleep(4.0 - elapsed)
                    self._last_gemini_call = time.monotonic()
                async with self._get_client() as ephemeral_client:
                    resp = await ephemeral_client.post(url, json=payload)
            else:
                resp = await client.post(url, json=payload)

            if resp.status_code in (429, 503) and attempt < max_attempts - 1:
                retry_after = resp.headers.get("Retry-After")
                try:
                    wait_sec = float(retry_after) if retry_after else 10.0 * (attempt + 1)
                except ValueError:
                    wait_sec = 10.0 * (attempt + 1)
                wait_sec = min(max(wait_sec, 5.0), 60.0)
                logger.warning(
                    "Gemini rate limit (%s). Attesa %.1fs prima del tentativo %d/%d.",
                    resp.status_code,
                    wait_sec,
                    attempt + 2,
                    max_attempts,
                )
                await asyncio.sleep(wait_sec)
                continue

            resp.raise_for_status()
            data = resp.json()
            return data["candidates"][0]["content"]["parts"][0]["text"]

        raise RuntimeError("Chiamata Gemini fallita dopo i tentativi massimi.")

    async def extract_metadata(
        self,
        text: str,
        relative_path: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/png",
    ) -> DocumentExtraction:
        """Estrae metadati strutturati tramite LLM, con fallback euristico in caso di errore."""
        # Difesa in profondità privacy: impedisce l'invio all'LLM (locale o cloud) di file esclusi
        is_excluded, excl_reason = should_exclude(Path(relative_path), Path("."))
        if is_excluded:
            logger.warning(
                "Invio LLM bloccato per policy privacy su '%s': %s",
                relative_path,
                excl_reason,
            )
            raise ValueError(
                f"Accesso LLM negato per policy privacy ({excl_reason}): {relative_path}"
            )

        system_prompt = (
            "Sei un assistente specializzato nell'archiviazione e indicizzazione di documenti personali e aziendali.\n"
            "Analizza il percorso del file e il testo fornito per produrre un JSON valido con i metadati del documento.\n\n"
            f"Categorie permesse (scegline esattamente una):\n{json.dumps(CATEGORIES, ensure_ascii=False)}\n"
            "Note sulle categorie:\n"
            '- Usa "Alimenti" SOLO per assegni di mantenimento/spese legali familiari, MAI per cibo o ricette.\n'
            '- Usa "Ricette" per ricette di cucina.\n'
            '- Se nessuna categoria è chiaramente adatta, usa "Altro".\n\n'
            "Devi rispondere ESCLUSIVAMENTE con un oggetto JSON valido e compatto su una sola riga (senza indentazione) contenente le seguenti chiavi:\n"
            '- "categoria": (stringa, esattamente una tra quelle permesse)\n'
            '- "tags": (lista di max 3 stringhe brevi)\n'
            '- "titolo_parlante": (stringa breve e descrittiva, max 12 parole)\n'
            '- "sintesi": (1 sola frase riassuntiva concisa, max 25 parole)\n'
            '- "data_documento": (stringa formato YYYY-MM-DD o YYYY, oppure null)\n'
            '- "data_scadenza": (stringa formato YYYY-MM-DD o null)\n'
            '- "importo": (numero float o null)\n'
            '- "valuta": (stringa es. "EUR")\n'
            '- "beneficiario": (stringa es. ente/azienda emittente o null)\n'
            '- "causale": (stringa causale/oggetto breve o null)\n'
            '- "persona": (stringa nome persona a cui è intestato o null)\n'
            '- "confidenza": (float tra 0.0 e 1.0)\n'
        )

        truncated_text = text[:3200] if text else "Nessun testo estratto."
        user_prompt = f"Percorso file: {relative_path}\n\nTesto estratto (estratto iniziale):\n{truncated_text}"

        try:
            if self.settings.llm_provider == "gemini" and image_bytes is not None:
                raw_response = await self._call_gemini(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    json_mode=True,
                    image_bytes=image_bytes,
                    image_mime=image_mime,
                )
            else:
                raw_response = await self.chat_completion(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    json_mode=True,
                )
            cleaned_json = self._extract_json_block(raw_response)
            parsed = json.loads(cleaned_json)

            # Normalizzazione difensiva dei campi opzionali/default per evitare falsi fallback Pydantic
            if parsed.get("categoria") not in CATEGORIES:
                parsed["categoria"] = "Altro"
            if not parsed.get("valuta"):
                parsed["valuta"] = "EUR"
            if parsed.get("tags") is None:
                parsed["tags"] = []
            if parsed.get("confidenza") is None:
                parsed["confidenza"] = 0.8
            if not parsed.get("titolo_parlante"):
                parsed["titolo_parlante"] = Path(relative_path).name
            if not parsed.get("sintesi"):
                parsed["sintesi"] = f"Documento: {Path(relative_path).name}"

            return DocumentExtraction.model_validate(parsed)

        except Exception as e:
            # Se Gemini fallisce (es. quota esaurita), prova il server locale se configurato
            if self.settings.llm_provider == "gemini" and self._custom_client is None and self.settings.local_llm_url:
                try:
                    logger.info("Fallback su LLM locale per '%s' dopo errore Gemini: %s", relative_path, e)
                    raw_local = await self._call_local(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        json_mode=True,
                    )
                    cleaned_local = self._extract_json_block(raw_local)
                    parsed_local = json.loads(cleaned_local)
                    if parsed_local.get("categoria") not in CATEGORIES:
                        parsed_local["categoria"] = "Altro"
                    return DocumentExtraction.model_validate(parsed_local)
                except Exception as local_err:
                    logger.warning("Anche fallback LLM locale fallito per '%s': %s", relative_path, local_err)

            logger.warning(
                "Estrazione LLM fallita per '%s' (%s). Applico fallback euristico.",
                relative_path,
                e,
            )
            return self._heuristic_fallback(relative_path, text)

    @staticmethod
    def _extract_json_block(raw_text: str) -> str:
        """Estrae una stringa JSON pulita anche se circondata da markdown codeblock."""
        text = raw_text.strip()
        # Se racchiuso in ```json ... ```
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            return match.group(1).strip()

        # Altrimenti individua la prima parentesi graffa e l'ultima
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return text[start : end + 1].strip()

        return text

    def _deduce_category(self, relative_path: str, text: str) -> str:
        """Deduce una categoria sensata da percorso e testo."""
        combined = f"{relative_path} {text[:1000]}".lower()

        keywords_map: dict[str, list[str]] = {
            "Ricette": ["ricetta", "ricette", "ingredienti", "cottura"],
            "Alimenti": ["alimenti", "mantenimento", "assegno di mantenimento"],
            "Utenze e Bollette": ["bolletta", "energia", "luce", "gas", "enel", "telecom", "vodafone", "fastweb", "a2a", "iren", "acqua"],
            "Pagamenti": ["fattura", "bonifico", "quietanza", "ricevuta", "scontrino", "pos", "f24"],
            "Fisco e Tasse": ["tasse", "ade", "agenzia entrate", "730", "unico", "imu", "tari", "irpef", "cud", "certificazione unica"],
            "Banca e Finanza": ["estratto conto", "banca", "conto corrente", "iban", "mutuo", "finanziamento", "carta di credito"],
            "Documenti di identità": ["carta identita", "passaporto", "patente", "codice fiscale", "tessera sanitaria"],
            "Condominio": ["condominio", "amministratore", "verbale assemblea", "millesimi", "riparto"],
            "Casa": ["rogito", "locazione", "affitto", "catasto", "planimetria", "compravendita"],
            "Salute e Sanità": ["visita", "referto", "medico", "ospedale", "asl", "analisi", "farmacia", "ticket"],
            "Auto e Multe": ["bollo auto", "multa", "verbale", "assicurazione auto", "revisione", "libretto"],
            "Assicurazioni": ["polizza", "assicurazione", "sinistro", "premio"],
            "Lavoro e Previdenza": ["busta paga", "cedolino", "inps", "contratto lavoro", "stipendio", "dimissioni"],
            "Certificati": ["certificato", "stato di famiglia", "residenza", "nascita", "laurea", "diploma"],
            "Garanzie": ["garanzia", "warranty", "scontrino garanzia"],
            "Manuali e Documentazione": ["manuale", "istruzioni", "datasheet", "guida"],
            "Contratti e Legale": ["contratto", "accordo", "avvocato", "tribunale", "diffida"],
        }

        for cat, kws in keywords_map.items():
            if any(kw in combined for kw in kws):
                return cat

        return "Altro"

    def _heuristic_fallback(self, relative_path: str, text: str) -> DocumentExtraction:
        """Genera un DocumentExtraction deterministico con confidenza=0.2 in caso di LLM down."""
        file_name = relative_path.split("/")[-1]
        name_no_ext = re.sub(r"\.[a-zA-Z0-9]+$", "", file_name).replace("_", " ").replace("-", " ")
        categoria = self._deduce_category(relative_path, text)

        # Cerca una data (YYYY-MM-DD, DD/MM/YYYY o solo anno YYYY)
        data_doc: str | None = None
        iso_match = re.search(r"\b(20\d{2}|19\d{2})[-/](\d{2})[-/](\d{2})\b", text[:2000])
        it_match = re.search(r"\b(\d{2})[-/](\d{2})[-/](20\d{2}|19\d{2})\b", text[:2000])
        if iso_match:
            data_doc = f"{iso_match.group(1)}-{iso_match.group(2)}-{iso_match.group(3)}"
        elif it_match:
            data_doc = f"{it_match.group(3)}-{it_match.group(2)}-{it_match.group(1)}"
        else:
            year_match = re.search(r"\b(20\d{2}|19\d{2})\b", f"{relative_path} {text[:1000]}")
            if year_match:
                data_doc = year_match.group(1)

        # Cerca un eventuale importo
        importo: float | None = None
        amount_match = re.search(r"(?:€|eur|euro)?\s*(\d+[.,]\d{2})\s*(?:€|eur|euro)?", text[:2000], re.IGNORECASE)
        if amount_match:
            try:
                raw_amt = amount_match.group(1).strip()
                if "," in raw_amt and "." in raw_amt:
                    if raw_amt.find(".") < raw_amt.find(","):
                        clean_val = raw_amt.replace(".", "").replace(",", ".")
                    else:
                        clean_val = raw_amt.replace(",", "")
                elif "," in raw_amt:
                    clean_val = raw_amt.replace(",", ".")
                else:
                    clean_val = raw_amt
                importo = float(clean_val)
            except ValueError:
                importo = None

        sintesi = text[:200].replace("\n", " ").strip() if text else f"Documento: {file_name}"
        tags = [p for p in relative_path.split("/")[:-1] if p and not p.startswith(".")]
        if not tags:
            tags = ["da-verificare"]

        return DocumentExtraction(
            categoria=categoria,
            tags=tags[:5],
            titolo_parlante=name_no_ext.strip().capitalize() or file_name,
            sintesi=sintesi,
            data_documento=data_doc,
            data_scadenza=None,
            importo=importo,
            valuta="EUR",
            beneficiario=None,
            causale=None,
            persona=None,
            confidenza=0.2,
        )
