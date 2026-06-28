import duckdb
import time
import random
import os
from datetime import datetime
from pydantic import BaseModel

SHARED_DIR = "/shared"
os.makedirs(SHARED_DIR, exist_ok=True)

class SKU(BaseModel):
    ean: str
    arquetipo: str
    stock: int
    demanda_proyectada: int

def init_db():
    conn = duckdb.connect(':memory:')
    conn.execute("CREATE TABLE ventas (ean VARCHAR, arquetipo VARCHAR, stock INTEGER, demanda_proyectada INTEGER)")
    return conn

def generar_lote():
    # 200 SKUs totales
    arquetipos = (
        ['Normal'] * 120 + 
        ['Quiebre'] * 30 + 
        ['Spike'] * 20 + 
        ['Falla Maestro'] * 20 + 
        ['Venta Muerta'] * 10
    )
    
    registros = []
    for i, arq in enumerate(arquetipos):
        ean = f"779{str(i).zfill(5)}"
        if arq == 'Normal':
            stock, dem = random.randint(50, 100), random.randint(5, 20)
        elif arq == 'Quiebre':
            stock, dem = random.randint(0, 10), random.randint(15, 40)
        elif arq == 'Spike':
            stock, dem = random.randint(20, 50), random.randint(100, 300)
        elif arq == 'Falla Maestro':
            ean = f"999{str(i).zfill(5)}" # EAN no existe en SAP
            stock, dem = 10, 50
        else: # Venta Muerta
            stock, dem = random.randint(20, 50), 0
            
        registros.append((ean, arq, stock, dem))
    return registros

def main():
    print("Iniciando Nodara EDI Sim...")
    conn = init_db()
    
    while True:
        conn.execute("DELETE FROM ventas")
        lote = generar_lote()
        conn.executemany("INSERT INTO ventas VALUES (?, ?, ?, ?)", lote)
        
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        outfile = os.path.join(SHARED_DIR, f"edi_batch_{timestamp}.json")
        
        # Filtro DuckDB: Solo quiebres, spikes y errores
        query = "SELECT * FROM ventas WHERE arquetipo IN ('Quiebre', 'Spike', 'Falla Maestro')"
        conn.execute(f"COPY ({query}) TO '{outfile}' (FORMAT JSON, ARRAY TRUE)")
        print(f"Lote generado: {outfile}")
        
        time.sleep(30) # Ciclo acelerado para la simulación

if __name__ == '__main__':
    main()
