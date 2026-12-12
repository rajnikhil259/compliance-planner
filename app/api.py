from fastapi import FastAPI

app = FastAPI(title="Compliance Planner")


@app.get("/health")
async def health():
    return {"status": "ok"}