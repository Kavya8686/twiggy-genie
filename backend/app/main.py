from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.eval import router as eval_router
from app.api.profile import router as profile_router
from app.api.restaurants import router as restaurants_router
from app.core.event_loop import configure_event_loop_policy

configure_event_loop_policy()

app = FastAPI(title="Twiggy Genie")
app.include_router(auth_router)
app.include_router(profile_router)
app.include_router(eval_router)
app.include_router(restaurants_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
