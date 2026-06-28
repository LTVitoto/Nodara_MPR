# 🚀 Nodara AI Supply Chain: Motor Predictivo de Reabastecimiento (MPR)

![Python](https://img.shields.io/badge/Python-3.11-blue?logo=python&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-OData_Mock-009688?logo=fastapi&logoColor=white)
![Ollama](https://img.shields.io/badge/AI-Ollama_Llama3.2-black)
![SAP](https://img.shields.io/badge/SAP-S/4HANA_Ready-blue)

**Nodara MPR** es una prueba de concepto (PoC) avanzada de arquitectura *Enterprise* que automatiza el reabastecimiento en retail (VMI) utilizando Inteligencia Artificial Local (LLMs), datos de Sell-out en tiempo real (EDI) y el protocolo MCP para interactuar con sistemas ERP como SAP S/4HANA.

Este repositorio contiene la infraestructura base funcional, demostrando cómo pasar de una cadena de suministro reactiva a un ecosistema predictivo y transaccional 100% autónomo.

---

## 🏗️ Arquitectura del Sistema

El proyecto está orquestado en contenedores Docker y se divide en tres microservicios principales comunicados mediante un volumen compartido y peticiones HTTP seguras:

1. **📦 Nodara EDI Sim (`edi-sim`)**
   * **Rol:** Generador de datos sintéticos.
   * **Descripción:** Utiliza **DuckDB** para simular el comportamiento de demanda de cientos de SKUs (Quiebres, Spikes promocionales, Inventario Sano). Genera lotes RAW en formato JSON emulando el documento EDI 852 (Sell-out).
   
2. **🧠 Nodara MPR (`mpr`)**
   * **Rol:** El orquestador y motor de toma de decisiones.
   * **Descripción:** Implementa una **Arquitectura Medallón (Bronce, Plata, Oro)** soportada por SQLite3 para garantizar transacciones ACID. 
     * *Plata:* Calcula la Demanda Proyectada cruzando los datos del EDI con el *Lead Time* de SAP.
     * *Oro:* Inyecta el contexto matemático a **Ollama 3.2** para que la IA decida la acción a tomar, validando su salida estricta con **Pydantic**.
   * **Observabilidad:** Integrado con **Langfuse** para trazabilidad completa de los prompts y latencias del LLM.

3. **🏢 Nodara S4 Sim (`s4-sim`)**
   * **Rol:** Emulador API de SAP S/4HANA.
   * **Descripción:** Desarrollado en **FastAPI**, expone endpoints OData V4 simulando el comportamiento del ERP. Implementa validación estricta de **Tokens CSRF** y Cookies de sesión para probar la resiliencia de la integración B2B.

---

## 🛠️ Stack Tecnológico

* **Orquestación:** Docker & Docker Compose
* **Backend:** Python 3.11, FastAPI, Pydantic, SQLAlchemy
* **Bases de Datos:** DuckDB (Data Generation), SQLite3 (ACID Pipeline), PostgreSQL 15 (Langfuse DB)
* **Inteligencia Artificial:** Ollama (Llama 3.2), Langfuse (LLMOps)

---

## 🚀 Cómo Ejecutar el Proyecto (Quick Start)

### Prerrequisitos
1. Docker y Docker Compose instalados.
2. [Ollama](https://ollama.com/) instalado en tu máquina host y el modelo descargado:
   ```bash
   ollama pull llama3.2

Clona este repositorio:

https://github.com/LTVitoto/Nodara_MPR

Levanta la infraestructura con Docker Compose:

docker-compose up -d --build

Verifica el estado de los contenedores:

docker-compose ps

Validación
Observabilidad LLM: Accede a http://localhost:3000 para entrar a Langfuse y ver las trazas de pensamiento de la IA en tiempo real (Crea un usuario local la primera vez).

Logs del MPR: Revisa cómo la IA procesa los lotes y ejecuta llamadas a SAP:

docker-compose logs -f mpr

🤝 Implementación Corporativa
Este repositorio expone el núcleo funcional y la arquitectura base de Nodara MPR. Sin embargo, sabemos que cada empresa de consumo masivo o retail tiene ecosistemas SAP personalizados, reglas de negocio específicas y modelos de Machine Learning únicos (ej. integraciones con SAP RAP, Fiori Elements, Modelos XGBoost para predicción).

¿Te interesa llevar esta tecnología a tu operación?
Si buscas erradicar los quiebres de stock y automatizar tu reposición de extremo a extremo, mi equipo de trabajo y yo estamos disponibles para implementar, escalar y adaptar esta solución directamente en tu infraestructura.


