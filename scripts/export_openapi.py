"""Export FastAPI's auto-generated OpenAPI 3.1 spec + Swagger UI into _site/ for GitHub Pages."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DB_PATH"] = ":memory:"

from server.main import create_app  # noqa: E402

OUT_DIR = ROOT / "_site"

SWAGGER_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>CKKS Store Server API</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css">
</head>
<body style="margin:0">
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script>
    window.ui = SwaggerUIBundle({
      url: './openapi.json',
      dom_id: '#swagger-ui',
      deepLinking: true,
    });
  </script>
</body>
</html>
"""


def main() -> None:
    app = create_app(db_path=":memory:")
    schema = app.openapi()
    app.state.db.close()

    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True)

    (OUT_DIR / "openapi.json").write_text(json.dumps(schema, indent=2), encoding="utf-8")
    (OUT_DIR / "index.html").write_text(SWAGGER_HTML, encoding="utf-8")
    (OUT_DIR / ".nojekyll").write_text("", encoding="utf-8")

    print(f"Exported automatic API docs to {OUT_DIR}:")
    for name in ("index.html", "openapi.json", ".nojekyll"):
        print(f"  - {name} ({(OUT_DIR / name).stat().st_size} bytes)")


if __name__ == "__main__":
    main()
