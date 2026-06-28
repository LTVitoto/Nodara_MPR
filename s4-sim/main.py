from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, Column, String, Integer
from sqlalchemy.orm import declarative_base, sessionmaker
import uuid

app = FastAPI(title="Nodara S4 Sim")

# Base de datos SQLite
engine = create_engine("sqlite:///./s4hana.db", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class Material(Base):
    __tablename__ = "materials"
    ean = Column(String, primary_key=True, index=True)
    stock_transito = Column(Integer, default=0)

Base.metadata.create_all(bind=engine)

@app.on_event("startup")
def startup_event():
    db = SessionLocal()
    # Catálogo base de SKUs falsos
    if db.query(Material).count() == 0:
        for i in range(180): # Los 20 restantes son fallas maestras
            ean = f"779{str(i).zfill(5)}"
            db.add(Material(ean=ean, stock_transito=10))
        db.commit()
    db.close()

@app.middleware("http")
async def csrf_middleware(request: Request, call_next):
    # GET para obtener CSRF Token
    if request.method == "GET" and request.headers.get("x-csrf-token") == "Fetch":
        response = await call_next(request)
        token = uuid.uuid4().hex
        response.headers["x-csrf-token"] = token
        response.set_cookie("sap_session", "session_" + token)
        return response
    
    # Validación POST/PATCH
    if request.method in ["POST", "PATCH", "PUT", "DELETE"]:
        token = request.headers.get("x-csrf-token")
        cookie = request.cookies.get("sap_session")
        if not token or not cookie or cookie != "session_" + token:
            return JSONResponse(status_code=403, content={"error": "CSRF Token Validation Failed"})
            
    return await call_next(request)

# Endpoints OData V4
@app.get("/sap/opu/odata4/sap/api_material_document/srvd_a2x/sap/materialdocument/0001/MaterialDocument")
def get_material(request: Request):
    # Dummy filter logic
    return {
        "@odata.context": "$metadata#MaterialDocument",
        "value": [{"Material": "Mocked", "StockInTransit": 10}]
    }

@app.post("/sap/opu/odata4/sap/api_product/srvd_a2x/sap/product/0002/Product", status_code=201)
async def create_product(request: Request):
    data = await request.json()
    ean = data.get("Product")
    db = SessionLocal()
    db.merge(Material(ean=ean, stock_transito=0))
    db.commit()
    db.close()
    return {"@odata.context": "$metadata#Product", "value": [data]}

@app.post("/sap/opu/odata4/sap/api_purchaseorder_process/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder", status_code=201)
async def create_po(request: Request):
    data = await request.json()
    return {"@odata.context": "$metadata#PurchaseOrder", "value": [data]}
