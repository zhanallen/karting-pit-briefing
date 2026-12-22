import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from .api.routes import router

app = FastAPI(
    title="Karting Telemetry API",
    description="High-frequency telemetry logging, lap timing, and spline analysis for Go-Karting",
    version="1.0.0"
)

# CORS setup: allows iPad on VPN, localhost, or any local network client to connect seamlessly
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)

@app.get("/health")
def health_check():
    return {"status": "ok", "service": "karting-telemetry-api", "version": "1.0.0"}

# If web build exists in static directory, serve it directly as fallback
static_web_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../static"))
if os.path.isdir(static_web_dir):
    app.mount("/", StaticFiles(directory=static_web_dir, html=True), name="static_web")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
