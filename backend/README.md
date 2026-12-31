# Backend

Set `DATABASE_URL` in `backend/.env` or the deployment environment. The
application loads the local file independently of the current working directory
and uses SQLAlchemy's async psycopg 3 driver.

Run the API from the `backend` directory with `uv run python -m app` (or
`uv run twiggy-genie`). This launcher applies the Windows selector event-loop
policy before Uvicorn starts; Linux keeps its default event loop.

Check database connectivity with `uv run python -m scripts.check_db` from the
`backend` directory. The script runs `SELECT 1` and prints only its result.

## Restaurant API

Both endpoints require `diet` and `city`. `allergens` can be repeated, and
`budget` defaults to `500`. Restaurant search also accepts an optional `text`
filter. Valid diets are `veg`, `jain`, `eggetarian`, and `nonveg`.

```text
GET /api/restaurants?diet=veg&city=Bengaluru&budget=500&allergens=peanut
GET /api/restaurants/R007/menu?diet=veg&city=Bengaluru&allergens=peanut
```

The restaurant list returns safe dish matches; the menu includes dishes with
their safety flags. Unknown cities and invalid profile values return `422`;
the menu endpoint returns `404` for unknown restaurants or restaurants outside
the requested city. Restaurant descriptions are not included in either response.

## Database setup

From the `backend` directory, with `DATABASE_URL` configured:

```powershell
uv run alembic upgrade head
uv run python -m app.db.seed
uv run pytest tests/test_seed.py
```
