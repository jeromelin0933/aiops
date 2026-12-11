"""Fixed same-origin page and asset routes for the dashboard."""

from pathlib import Path

from product_api.service import valid_id


_ASSETS = {
    "index.html": "text/html; charset=utf-8",
    "dashboard.css": "text/css; charset=utf-8",
    "dashboard.js": "text/javascript; charset=utf-8",
}


def content(path, query):
    if query:
        return None
    if (path in ([""], ["knowledge-candidates"])
            or (len(path) == 2 and path[0] in ("incidents", "knowledge-candidates") and valid_id(path[1]))):
        name = "index.html"
    elif len(path) == 2 and path[0] == "dashboard-assets" and path[1] in _ASSETS:
        name = path[1]
    else:
        return None
    return _ASSETS[name], (Path(__file__).parent / "assets" / name).read_bytes()
