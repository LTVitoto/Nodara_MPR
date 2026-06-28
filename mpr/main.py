import os
import time
import json
import requests
from pydantic import BaseModel, ValidationError
from langfuse import Langfuse

SHARED_DIR = "/shared"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://host.docker.internal:11434")
S4_SIM_URL = os.getenv("S4_SIM_URL", "http://s4-sim:8000")

# Setup Langfuse
try:
    lf = Langfuse(
        public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
        secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
        host=os.getenv("LANGFUSE_HOST")
    )
except Exception as e:
    print(f"Warning: Langfuse init failed: {e}")
    lf = None

class MPRResponse(BaseModel):
    action_required: bool
    tool_call: str
    cantidad: int
    ean: str

def get_sap_csrf_token():
    headers = {"X-CSRF-Token": "Fetch"}
    url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_material_document/srvd_a2x/sap/materialdocument/0001/MaterialDocument"
    resp = requests.get(url, headers=headers)
    return resp.headers.get("x-csrf-token"), resp.cookies.get_dict()

def execute_sap_tool(tool_name, ean, cantidad):
    try:
        token, cookies = get_sap_csrf_token()
        headers = {"X-CSRF-Token": token}
        
        if tool_name == "crear_material_mvm":
            url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_product/srvd_a2x/sap/product/0002/Product"
            payload = {"Product": ean, "BaseUnit": "EA"}
        else: # crear_pedido_vmi_sap
            url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_purchaseorder_process/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder"
            payload = {"PurchaseOrder": "PO_AUTO", "Material": ean, "Quantity": cantidad}
            
        resp = requests.post(url, headers=headers, cookies=cookies, json=payload)
        return resp.status_code == 201
    except Exception as e:
        print(f"SAP Tool Error: {e}")
        return False

def call_ollama(prompt, retries=3):
    trace = lf.trace(name="MPR_Inference") if lf else None
    
    current_prompt = prompt
    for attempt in range(retries):
        if trace:
            generation = trace.generation(name=f"ollama_attempt_{attempt}", prompt=current_prompt, model="llama3.2")
        
        try:
            payload = {
                "model": "llama3.2",
                "prompt": current_prompt,
                "format": "json",
                "stream": False
            }
            resp = requests.post(f"{OLLAMA_URL}/api/generate", json=payload)
            resp.raise_for_status()
            raw_response = resp.json().get("response", "{}")
            
            if generation:
                generation.end(completion=raw_response)
                
            # Validar con Pydantic
            parsed = MPRResponse.model_validate_json(raw_response)
            return parsed
            
        except (ValidationError, requests.exceptions.RequestException) as e:
            error_msg = f"Tu respuesta falló con error de sintaxis, corrígelo y responde en JSON válido. Error: {str(e)}"
            current_prompt = prompt + f"\n\nATENCIÓN: {error_msg}"
            print(f"Intento {attempt+1} fallido. Reintentando...")
            
    # Si falla 3 veces
    return None

def process_file(filepath):
    print(f"Procesando: {filepath}")
    with open(filepath, 'r') as f:
        data = json.load(f)
        
    fallos = []
    for item in data:
        prompt = f"Actua como Nodara MPR. Analiza el JSON y determina la reposición: {json.dumps(item)}. Responde SOLO en JSON."
        result = call_ollama(prompt)
        
        if result:
            if result.action_required:
                print(f"Ejecutando {result.tool_call} para {result.ean}...")
                execute_sap_tool(result.tool_call, result.ean, result.cantidad)
        else:
            fallos.append(item)
            
    if fallos:
        with open(os.path.join(SHARED_DIR, "zpending_log.json"), 'a') as f:
            for item in fallos:
                f.write(json.dumps(item) + "\n")
                
    os.remove(filepath)

def main():
    print("Iniciando Nodara MPR Watcher...")
    while True:
        archivos = [os.path.join(SHARED_DIR, f) for f in os.listdir(SHARED_DIR) if f.endswith('.json') and not f.startswith('zpending')]
        for arch in archivos:
            process_file(arch)
        time.sleep(10)

if __name__ == "__main__":
    main()
