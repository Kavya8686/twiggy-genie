# Backend

Set `DATABASE_URL` in `backend/.env` or the deployment environment. The
application loads the local file independently of the current working directory
and uses SQLAlchemy's async psycopg 3 driver.

Run the API from the `backend` directory with `uv run python -m app` (or
`uv run twiggy-genie`). This launcher applies the Windows selector event-loop
policy before Uvicorn starts; Linux keeps its default event loop.

Check database connectivity with `uv run python -m scripts.check_db` from the
`backend` directory. The script runs `SELECT 1` and prints only its result.

## Database setup

From the `backend` directory, with `DATABASE_URL` configured:

```powershell
uv run alembic upgrade head
uv run python -m app.db.seed
uv run pytest tests/test_seed.py
```
