from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import agent, analyze, applications, candidates, health, jobs, resumes
from app.db.session import init_db

app = FastAPI(title="Recruitment Agent MVP", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


app.include_router(health.router)
app.include_router(jobs.router, prefix="/api/jobs", tags=["jobs"])
app.include_router(resumes.router, prefix="/api/resumes", tags=["resumes"])
app.include_router(candidates.router, prefix="/api/candidates", tags=["candidates"])
app.include_router(applications.router, prefix="/api/applications", tags=["applications"])
app.include_router(analyze.router, prefix="/api/analyze", tags=["analyze"])
app.include_router(agent.router, prefix="/api/agent", tags=["agent"])
