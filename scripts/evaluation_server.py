"""Start the local business console with Langfuse evaluation management."""

import os
import uvicorn
from temporal_agent_kit.web.serve import create_app
from skill_eval_bindings import router as bindings
from skill_eval_runs import router as runs
from skill_eval_pages import router as pages


def studio_app():
    app = create_app()
    for router in (bindings, runs, pages):
        app.include_router(router)
    # Keep the console's single-segment static file fallback last.
    app.router.routes.sort(key=lambda route: getattr(route, "path", "") == "/{asset_name}")
    return app


if __name__ == "__main__":
    os.umask(0o077)
    os.environ.setdefault("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    uvicorn.run(studio_app(), host="127.0.0.1", port=8000)
