import os
import time
import json
import logging
import requests
from pathlib import Path
from threading import Lock
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from pydantic import BaseModel, ValidationError, Field
from langfuse import Langfuse

# =========================
# LOGGING (enterprise)
# =========================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("MPR")

# =========================
# CONFIG
# =========================

SHARED_DIR = Path("/shared")
SHARED_DIR.mkdir(parents=True, exist_ok=True)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://host.docker.internal:11434")
S4_SIM_URL = os.getenv("S4_SIM_URL")

if not S4_SIM_URL:
    raise RuntimeError("S4_SIM_URL no configurado")

# =========================
# THREAD SAFETY
# =========================

file_lock = Lock()

# =========================
# HTTP SESSION (robusta)
# =========================

session = requests.Session()

retries = Retry(
    total=3,
    backoff_factor=1,
    status_forcelist=[500, 502, 503, 504],
    allowed_methods=["POST", "GET"]
)

adapter = HTTPAdapter(max_retries=retries)
session.mount("http://", adapter)
session.mount("https://", adapter)

# =========================
# LANGFUSE
# =========================

lf = None

if os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
    try:
        lf = Langfuse(
            public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
            secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
            host=os.getenv("LANGFUSE_HOST")
        )
        log.info("Langfuse OK")
    except Exception as e:
        log.warning(f"Langfuse disabled: {e}")

# =========================
# MODEL (robusto)
# =========================

class MPRResponse(BaseModel):
    action_required: bool = Field(default=False)
    tool_call: str = Field(default="")
    cantidad: int = Field(default=0)
    ean: str = Field(default="")

# =========================
# SAFE JSON PARSER (anti LLM caos)
# =========================

def safe_parse(raw: str):
    try:
        data = json.loads(raw)
        return data
    except Exception:
        return None


def normalize(data: dict):
    return {
        "action_required": bool(data.get("action_required", False)),
        "tool_call": str(data.get("tool_call", "")),
        "cantidad": int(data.get("cantidad", 0) or 0),
        "ean": str(data.get("ean", "")),
    }

# =========================
# SAP HELPERS
# =========================

def get_sap_csrf_token():
    url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_material_document/srvd_a2x/sap/materialdocument/0001/MaterialDocument"

    resp = session.get(url, headers={"X-CSRF-Token": "Fetch"}, timeout=30)

    return resp.headers.get("x-csrf-token"), resp.cookies.get_dict()


def execute_sap_tool(tool_name, ean, cantidad):

    try:
        token, cookies = get_sap_csrf_token()

        headers = {"X-CSRF-Token": token}

        if tool_name == "crear_material_mvm":
            url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_product/srvd_a2x/sap/product/0002/Product"
            payload = {"Product": ean, "BaseUnit": "EA"}

        else:
            url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_purchaseorder_process/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder"
            payload = {
                "PurchaseOrder": "PO_AUTO",
                "Material": ean,
                "Quantity": cantidad
            }

        resp = session.post(url, headers=headers, cookies=cookies, json=payload, timeout=30)

        log.info(f"SAP {tool_name} -> {ean} ({resp.status_code})")

        return resp.status_code in (200, 201)

    except Exception as e:
        log.error(f"SAP ERROR: {e}")
        return False

# =========================
# OLLAMA CALL (enterprise hardened)
# =========================

def call_ollama(prompt, retries=3):

    trace = lf.trace(name="MPR_Inference") if lf else None

    current_prompt = prompt

    for attempt in range(retries):

        try:
            gen = None

            if trace:
                gen = trace.generation(
                    name=f"attempt_{attempt}",
                    model="llama3.2",
                    input=current_prompt
                )

            payload = {
                "model": "llama3.2",
                "prompt": current_prompt,
                "format": "json",
                "stream": False,
                "options": {
                    "temperature": 0.1
                }
            }

            resp = session.post(
                f"{OLLAMA_URL}/api/generate",
                json=payload,
                timeout=120
            )

            resp.raise_for_status()

            raw = resp.json().get("response", "{}")

            parsed_json = safe_parse(raw)

            if not parsed_json:
                raise ValueError("Invalid JSON from LLM")

            normalized = normalize(parsed_json)

            model_obj = MPRResponse.model_validate(normalized)

            if gen:
                gen.end(output=raw)

            return model_obj

        except Exception as e:

            log.warning(f"Attempt {attempt+1} failed: {e}")

            current_prompt = f"""
REGLA CRÍTICA:
Debes responder SOLO JSON válido.

FORMATO EXACTO:
{{
  "action_required": true,
  "tool_call": "crear_material_mvm",
  "cantidad": 10,
  "ean": "77900001"
}}

ERROR PREVIO: {str(e)}

INPUT:
{prompt}
"""

            if gen:
                try:
                    gen.end(output=str(e), level="ERROR")
                except:
                    pass

            time.sleep(1.5 * (attempt + 1))

    return None

# =========================
# PIPELINE
# =========================

def process_file(filepath: Path):

    log.info(f"Procesando {filepath.name}")

    try:
        with filepath.open("r") as f:
            data = json.load(f)

        failures = []

        for item in data:

            prompt = f"""
Eres un motor MPR determinista.

Decide reposición.

RESPONDE SOLO JSON:
{{
  "action_required": boolean,
  "tool_call": string,
  "cantidad": integer,
  "ean": string
}}

DATA:
{json.dumps(item)}
"""

            result = call_ollama(prompt)

            if result and result.action_required:

                log.info(f"EXEC {result.tool_call} -> {result.ean}")

                execute_sap_tool(
                    result.tool_call,
                    result.ean,
                    result.cantidad
                )
            else:
                failures.append(item)

        if failures:
            with open(SHARED_DIR / "zpending_log.json", "a") as f:
                for x in failures:
                    f.write(json.dumps(x) + "\n")

        filepath.unlink()

    except Exception as e:
        log.error(f"FILE ERROR {filepath}: {e}")

# =========================
# WATCHER LOOP
# =========================

def main():

    log.info("MPR Watcher started")

    while True:

        files = [
            f for f in SHARED_DIR.glob("*.json")
            if not f.name.startswith("zpending")
        ]

        for f in files:
            with file_lock:
                process_file(f)

        time.sleep(5)


# =========================
# ENTRYPOINT
# =========================

if __name__ == "__main__":
    main()