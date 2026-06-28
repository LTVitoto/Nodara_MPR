import os
import time
import json
import logging
import sqlite3
import requests
from pathlib import Path
from threading import Lock
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from pydantic import BaseModel, ValidationError, Field
from langfuse import Langfuse

# =========================
# LOGGING
# =========================
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("MPR_MEDALLION")

# =========================
# CONFIG
# =========================
SHARED_DIR = Path("/shared")
SHARED_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = SHARED_DIR / "mpr_medallion.db"

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://host.docker.internal:11434")
S4_SIM_URL = os.getenv("S4_SIM_URL", "http://s4-sim:8000")
file_lock = Lock()

# HTTP Session setup
session = requests.Session()
retries = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
session.mount("http://", HTTPAdapter(max_retries=retries))

# Langfuse setup
lf = None
if os.getenv("LANGFUSE_PUBLIC_KEY"):
    try:
        lf = Langfuse(
            public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
            secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
            host=os.getenv("LANGFUSE_HOST")
        )
    except Exception as e:
        log.warning(f"Langfuse disabled: {e}")

# =========================
# MODELS
# =========================
class MPRResponse(BaseModel):
    action_required: bool = Field(default=False)
    tool_call: str = Field(default="")
    cantidad: int = Field(default=0)
    ean: str = Field(default="")

# =========================
# DATABASE INIT (ACID Medallion)
# =========================
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # BRONCE: Datos RAW del EDI 852
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bronze_edi_raw (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT,
            timestamp TEXT,
            retailer_id TEXT,
            store_id TEXT,
            ean TEXT,
            ventas_ultimas_4h INTEGER,
            stock_disponible INTEGER,
            status TEXT DEFAULT 'NEW'
        )
    """)
    
    # PLATA: Pre-procesamiento y Matemática MPR
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS silver_enriched (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bronze_id INTEGER,
            ean TEXT,
            ventas_ultimas_4h INTEGER,
            stock_disponible INTEGER,
            stock_transito_sap INTEGER,
            lead_time_horas INTEGER,
            demanda_proyectada INTEGER,
            arquetipo TEXT,
            status TEXT DEFAULT 'NEW',
            FOREIGN KEY(bronze_id) REFERENCES bronze_edi_raw(id)
        )
    """)
    
    # ORO: Decisiones de IA y Transacciones SAP
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS gold_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            silver_id INTEGER,
            ean TEXT,
            action_required BOOLEAN,
            tool_call TEXT,
            cantidad INTEGER,
            sap_status TEXT,
            observaciones TEXT,
            FOREIGN KEY(silver_id) REFERENCES silver_enriched(id)
        )
    """)
    conn.commit()
    return conn

# =========================
# SAP HELPERS & OLLAMA (Lógica Mantenida)
# =========================
def get_sap_csrf_token():
    url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_material_document/srvd_a2x/sap/materialdocument/0001/MaterialDocument"
    resp = session.get(url, headers={"X-CSRF-Token": "Fetch"}, timeout=10)
    return resp.headers.get("x-csrf-token"), resp.cookies.get_dict()

def get_stock_transito(ean):
    # Simula la extracción de tránsito desde MATDOC en SAP
    try:
        url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_material_document/srvd_a2x/sap/materialdocument/0001/MaterialDocument"
        resp = session.get(url, headers={"Accept": "application/json"}, timeout=5)
        # Mocking: Si el EAN empieza en 999 simulamos que NO EXISTE (Falla Maestro)
        if ean.startswith("999"): return -1 
        return 0 # Asumimos 0 tránsito para el resto en este mock
    except:
        return 0

def execute_sap_tool(tool_name, ean, cantidad):
    try:
        token, cookies = get_sap_csrf_token()
        headers = {"X-CSRF-Token": token}
        
        if tool_name == "crear_material_mvm":
            url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_product/srvd_a2x/sap/product/0002/Product"
            payload = {"Product": ean, "BaseUnit": "EA"}
        else:
            url = f"{S4_SIM_URL}/sap/opu/odata4/sap/api_purchaseorder_process/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder"
            payload = {"PurchaseOrder": "PO_AUTO", "Material": ean, "Quantity": cantidad}
            
        resp = session.post(url, headers=headers, cookies=cookies, json=payload, timeout=10)
        return resp.status_code in (200, 201)
    except Exception as e:
        log.error(f"SAP ERROR: {e}")
        return False

def call_ollama(prompt, retries=3):
    trace = lf.trace(name="MPR_Medallion_Inference") if lf else None
    current_prompt = prompt
    
    for attempt in range(retries):
        try:
            payload = {"model": "llama3.2", "prompt": current_prompt, "format": "json", "stream": False, "options": {"temperature": 0.1}}
            resp = session.post(f"{OLLAMA_URL}/api/generate", json=payload, timeout=60)
            resp.raise_for_status()
            raw = resp.json().get("response", "{}")
            
            parsed = json.loads(raw)
            return MPRResponse.model_validate(parsed)
        except Exception as e:
            current_prompt = f"REGLA CRÍTICA: Responde SOLO JSON válido.\nERROR PREVIO: {str(e)}\nINPUT:\n{prompt}"
            time.sleep(1)
    return None

# =========================
# MEDALLION PIPELINE (ACID TRANSACTIONS)
# =========================
def process_bronze_to_silver(conn):
    cursor = conn.cursor()
    # Extraemos RAW pendiente de procesar
    cursor.execute("SELECT id, ean, ventas_ultimas_4h, stock_disponible FROM bronze_edi_raw WHERE status = 'NEW'")
    raw_records = cursor.fetchall()
    
    for record in raw_records:
        bronze_id, ean, ventas_4h, stock = record
        
        # 1. Consultar SAP
        transito = get_stock_transito(ean)
        
        # 2. Matemática (Demanda Proyectada) - Asumimos Lead Time 12h
        lead_time = 12
        tasa_consumo = ventas_4h / 4
        demanda_proyectada = int(tasa_consumo * lead_time)
        
        # 3. Arquetipo (Reglas de Negocio)
        if transito == -1:
            arquetipo = "Falla Maestro"
        elif tasa_consumo > 25: # Umbral ficticio para Spike
            arquetipo = "Spike"
        elif (stock + max(0, transito)) < demanda_proyectada:
            arquetipo = "Quiebre"
        else:
            arquetipo = "Normal"
            
        try:
            # Transacción ACID: Guardamos en Plata y marcamos Bronce como PROCESSED
            cursor.execute("BEGIN TRANSACTION")
            cursor.execute("""
                INSERT INTO silver_enriched 
                (bronze_id, ean, ventas_ultimas_4h, stock_disponible, stock_transito_sap, lead_time_horas, demanda_proyectada, arquetipo) 
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (bronze_id, ean, ventas_4h, stock, transito, lead_time, demanda_proyectada, arquetipo))
            
            cursor.execute("UPDATE bronze_edi_raw SET status = 'PROCESSED' WHERE id = ?", (bronze_id,))
            conn.commit()
        except Exception as e:
            conn.rollback()
            log.error(f"Error procesando Bronce -> Plata (ID: {bronze_id}): {e}")

def process_silver_to_gold(conn):
    cursor = conn.cursor()
    cursor.execute("SELECT id, ean, ventas_ultimas_4h, stock_disponible, stock_transito_sap, demanda_proyectada, arquetipo FROM silver_enriched WHERE status = 'NEW'")
    silver_records = cursor.fetchall()
    
    for record in silver_records:
        silver_id, ean, ventas, stock, transito, demanda, arquetipo = record
        
        if arquetipo == "Normal":
            # Directo a Oro sin llamar a IA
            cursor.execute("BEGIN TRANSACTION")
            cursor.execute("INSERT INTO gold_decisions (silver_id, ean, action_required, sap_status, observaciones) VALUES (?, ?, ?, ?, ?)", 
                           (silver_id, ean, False, 'IGNORED', 'Inventario Sano'))
            cursor.execute("UPDATE silver_enriched SET status = 'PROCESSED' WHERE id = ?", (silver_id,))
            conn.commit()
            continue
            
        # Armamos Prompt enriquecido para Ollama
        prompt = f"""
        Eres Nodara MPR. Decide si reponer inventario.
        Contexto Operativo: EAN {ean}, Ventas 4h: {ventas}, Stock: {stock}, Tránsito: {transito}.
        Análisis MPR: Demanda Proyectada {demanda}, Arquetipo: {arquetipo}.
        Responde SOLO en JSON.
        """
        
        result = call_ollama(prompt)
        
        try:
            cursor.execute("BEGIN TRANSACTION")
            if not result:
                # Cayó en ZPENDING_LLM (Fallo de Ollama x3)
                cursor.execute("INSERT INTO gold_decisions (silver_id, ean, action_required, sap_status, observaciones) VALUES (?, ?, ?, ?, ?)", 
                               (silver_id, ean, False, 'ZPENDING_LLM', 'Error de parseo LLM'))
            else:
                if result.action_required:
                    # Ejecutamos SAP
                    sap_success = execute_sap_tool(result.tool_call, result.ean, result.cantidad)
                    sap_status = 'EJECUTADO_SAP' if sap_success else 'ZPENDING_SAP'
                    
                    cursor.execute("INSERT INTO gold_decisions (silver_id, ean, action_required, tool_call, cantidad, sap_status) VALUES (?, ?, ?, ?, ?, ?)", 
                                   (silver_id, result.ean, True, result.tool_call, result.cantidad, sap_status))
                else:
                    cursor.execute("INSERT INTO gold_decisions (silver_id, ean, action_required, sap_status) VALUES (?, ?, ?, ?)", 
                                   (silver_id, result.ean, False, 'NO_ACTION'))

            cursor.execute("UPDATE silver_enriched SET status = 'PROCESSED' WHERE id = ?", (silver_id,))
            conn.commit()
        except Exception as e:
            conn.rollback()
            log.error(f"Error procesando Plata -> Oro (ID: {silver_id}): {e}")

# =========================
# FILE WATCHER
# =========================
def process_file(filepath: Path, conn):
    log.info(f"Ingestando RAW Data: {filepath.name}")
    try:
        with filepath.open("r") as f:
            data = json.load(f)
            
        cursor = conn.cursor()
        cursor.execute("BEGIN TRANSACTION")
        batch_id = filepath.stem
        
        for item in data:
            cursor.execute("""
                INSERT INTO bronze_edi_raw (batch_id, timestamp, retailer_id, store_id, ean, ventas_ultimas_4h, stock_disponible)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (batch_id, item.get('timestamp'), item.get('retailer_id'), item.get('store_id'), item.get('ean'), item.get('ventas_ultimas_4h'), item.get('stock_disponible')))
        
        conn.commit()
        filepath.unlink() # Eliminamos archivo solo tras el commit exitoso a Bronce
        
        # Disparamos el Pipeline Medallón
        process_bronze_to_silver(conn)
        process_silver_to_gold(conn)
        
    except Exception as e:
        conn.rollback()
        log.error(f"FILE ERROR {filepath}: {e}")

def main():
    log.info("MPR Medallion Pipeline started")
    conn = init_db()
    
    while True:
        files = [f for f in SHARED_DIR.glob("*.json") if not f.name.startswith("zpending")]
        for f in files:
            with file_lock:
                process_file(f, conn)
        time.sleep(5)

if __name__ == "__main__":
    main()