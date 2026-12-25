from fastapi import FastAPI

from app.core.event_loop import configure_event_loop_policy

configure_event_loop_policy()

app = FastAPI(title="Twiggy Genie")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
