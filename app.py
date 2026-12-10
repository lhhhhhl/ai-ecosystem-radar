"""ModelScope Studio (Gradio SDK) single-file entrypoint for AI Ecosystem Radar.

When running inside ModelScope's Gradio Studio runtime (where `gradio` is installed),
this launcher starts a genuine Gradio Blocks server on 0.0.0.0:7860 so ModelScope's
studio-launcher, `/config`, `/info`, and frontend iframe lifecycle work natively,
while mounting the full AI Ecosystem Radar portfolio & workbench (`/portfolio`,
`/workbench`, `/radar-static`, `/api/v1/*`) on the same FastAPI app and embedding
it edge-to-edge.

When `gradio` is not installed (e.g. Docker / local Python), it falls back directly
to the standalone Starlette/Uvicorn gateway (`radar_agent.gateway.server.main`).
"""
from __future__ import annotations

import inspect
import os
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "services" / "python-agent" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Defaults for ModelScope Studio (0.0.0.0:7860 + public demo protection)
os.environ.setdefault("API_HOST", "0.0.0.0")
os.environ.setdefault("PORT", os.getenv("GRADIO_SERVER_PORT") or "7860")
os.environ.setdefault("RADAR_LOCAL_DB", str(ROOT / "data" / "radar_demo.db"))
os.environ.setdefault("RADAR_DEMO_MODE", "true")
os.environ.setdefault("RADAR_SCHEDULER_ENABLED", "false")
os.environ.setdefault("GRADIO_SSR_MODE", "false")
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "false")

Path(os.environ["RADAR_LOCAL_DB"]).parent.mkdir(parents=True, exist_ok=True)

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from radar_agent.gateway.server import (
    PORTFOLIO_INDEX,
    STATIC_DIR,
    STATIC_INDEX,
    create_app,
    main as run_standalone,
)
from radar_agent.gateway.service import RadarGatewayEngine

FULLSCREEN_CSS = """
html, body {
  margin: 0 !important;
  padding: 0 !important;
  height: 100% !important;
  overflow: hidden !important;
}
.gradio-container {
  max-width: 100% !important;
  width: 100% !important;
  min-height: 100vh !important;
  height: 100vh !important;
  padding: 0 !important;
  margin: 0 !important;
  overflow: hidden !important;
}
.gradio-container .main,
.gradio-container .wrap,
.gradio-container .contain,
.gradio-container .gap,
#radar-frame-wrap,
#radar-frame-wrap > div,
#radar-frame-wrap .prose {
  padding: 0 !important;
  margin: 0 !important;
  gap: 0 !important;
  max-width: 100% !important;
  width: 100% !important;
  height: 100vh !important;
  min-height: 100vh !important;
  border: none !important;
}
#radar-frame {
  width: 100% !important;
  height: 100vh !important;
  border: 0 !important;
  display: block !important;
}
footer, .built-with, .show-api {
  display: none !important;
}
"""

FETCH_SHIM_SCRIPT = """<script>
(function () {
  var origFetch = window.fetch.bind(window);
  var baseUrl = window.location.href.replace(/\\/(workbench|portfolio)\\/?(\\?.*)?$/, "/");
  window.fetch = function (input, init) {
    if (typeof input === "string" && input.indexOf("/api/v1/") === 0) {
      input = new URL(input.slice(1), baseUrl).href;
    }
    return origFetch(input, init);
  };
})();
</script>"""


def _render_portfolio_html() -> str:
    html = PORTFOLIO_INDEX.read_text(encoding="utf-8")
    html = html.replace('href="static/', 'href="radar-static/')
    html = html.replace('href="/static/', 'href="radar-static/')
    html = html.replace('src="static/', 'src="radar-static/')
    html = html.replace('src="/static/', 'src="radar-static/')
    return html


def _render_workbench_html(demo_mode: bool = True) -> str:
    html = STATIC_INDEX.read_text(encoding="utf-8")
    if demo_mode and '<body data-demo="true">' not in html:
        html = html.replace("<body>", '<body data-demo="true">', 1)
    # Use relative `radar-static/` so assets never collide with Gradio's `/static`
    # and keep working behind root-domain or subpath reverse proxies.
    html = html.replace('href="/static/', 'href="radar-static/')
    html = html.replace('href="static/', 'href="radar-static/')
    html = html.replace('src="/static/', 'src="radar-static/')
    html = html.replace('src="static/', 'src="radar-static/')
    if "</head>" in html:
        html = html.replace("</head>", f"  {FETCH_SHIM_SCRIPT}\n</head>", 1)
    else:
        html = FETCH_SHIM_SCRIPT + html
    return html


def _attach_radar_routes(host_app: Any, engine: RadarGatewayEngine, demo_mode: bool) -> None:
    radar_app = create_app(engine=engine, demo_mode=demo_mode)

    async def portfolio_index(_request: Request) -> HTMLResponse:
        if PORTFOLIO_INDEX.exists():
            return HTMLResponse(_render_portfolio_html())
        return HTMLResponse(_render_workbench_html(demo_mode=demo_mode))

    async def workbench_index(_request: Request) -> HTMLResponse:
        return HTMLResponse(_render_workbench_html(demo_mode=demo_mode))

    async def invoke_probe(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "radar-local-gateway"})

    custom_routes: list[Any] = [
        Route("/portfolio", portfolio_index, methods=["GET"]),
        Route("/portfolio/", portfolio_index, methods=["GET"]),
        Route("/workbench", workbench_index, methods=["GET"]),
        Route("/workbench/", workbench_index, methods=["GET"]),
        Route("/invoke", invoke_probe, methods=["GET", "POST"]),
    ]
    if STATIC_DIR.exists():
        custom_routes.append(Mount("/radar-static", app=StaticFiles(directory=str(STATIC_DIR)), name="radar-static"))

    for route in radar_app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/v1/") or path == "/healthz":
            custom_routes.append(route)

    host_app.router.routes[:0] = custom_routes
    host_app.state.engine = engine


def _launch_with_gradio() -> bool:
    try:
        import gradio as gr
    except ImportError:
        return False

    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("PORT") or os.getenv("GRADIO_SERVER_PORT") or "7860")
    db_path = os.getenv("RADAR_LOCAL_DB", str(ROOT / "data" / "radar_demo.db"))
    demo_mode = os.getenv("RADAR_DEMO_MODE", "true").strip().lower() in ("1", "true", "yes", "on")
    sched_env = os.getenv("RADAR_SCHEDULER_ENABLED")
    enable_scheduler = (
        sched_env.strip().lower() in ("1", "true", "yes", "on")
        if sched_env is not None
        else (not demo_mode)
    )

    engine = RadarGatewayEngine(
        db_path=db_path,
        bootstrap=True,
        enable_scheduler_thread=enable_scheduler,
        demo_mode=demo_mode,
    )

    block_params = inspect.signature(gr.Blocks.__init__).parameters
    block_kwargs: dict[str, Any] = {"title": "AI 动态雷达 — AI Ecosystem Radar"}
    if "css" in block_params:
        block_kwargs["css"] = FULLSCREEN_CSS
    if "fill_height" in block_params:
        block_kwargs["fill_height"] = True
    if "fill_width" in block_params:
        block_kwargs["fill_width"] = True

    html_params = inspect.signature(gr.HTML.__init__).parameters
    html_kwargs: dict[str, Any] = {"elem_id": "radar-frame-wrap"}
    if "padding" in html_params:
        html_kwargs["padding"] = False

    entry_target = "portfolio" if (demo_mode and PORTFOLIO_INDEX.exists()) else "workbench"
    iframe_markup = (
        f'<iframe id="radar-frame" src="{entry_target}" '
        'style="width:100%;height:100vh;border:0;display:block;" '
        'allow="clipboard-read; clipboard-write"></iframe>'
    )

    with gr.Blocks(**block_kwargs) as demo:
        gr.HTML(iframe_markup, **html_kwargs)

    launch_params = inspect.signature(demo.launch).parameters
    launch_kwargs: dict[str, Any] = {
        "server_name": host,
        "server_port": port,
        "prevent_thread_lock": True,
    }
    if "ssr_mode" in launch_params:
        launch_kwargs["ssr_mode"] = False
    if "show_api" in launch_params:
        launch_kwargs["show_api"] = False
    if "css" in launch_params and "css" not in block_kwargs:
        launch_kwargs["css"] = FULLSCREEN_CSS
    if "quiet" in launch_params:
        launch_kwargs["quiet"] = False

    launched = demo.launch(**launch_kwargs)
    gradio_app = launched[0] if isinstance(launched, tuple) else getattr(demo, "app", None)
    if gradio_app is None:
        raise RuntimeError("Gradio did not expose underlying FastAPI app instance")

    _attach_radar_routes(gradio_app, engine=engine, demo_mode=demo_mode)

    if hasattr(demo, "block_thread"):
        demo.block_thread()
    else:
        threading.Event().wait()
    return True


def main() -> None:
    if not _launch_with_gradio():
        run_standalone()


if __name__ == "__main__":
    main()
