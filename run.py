"""Run the bundled Web UI and API together on this computer."""

import argparse
import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--offline", action="store_true", help="Disable all model providers and credential changes"
    )
    parser.add_argument("--api-only", action="store_true", help="Allow running without a built frontend")
    args = parser.parse_args()
    if not args.api_only and not (ROOT / "frontend/dist/index.html").is_file():
        parser.error("Build the frontend with npm run build in frontend/ first.")
    sys.path.insert(0, str(ROOT / "backend"))
    from codepilot.app import create_app
    from codepilot.catalog import KEY_NAMES

    if args.offline:
        for name in KEY_NAMES:
            os.environ.pop(name, None)

    print(f"CodePilot AI  http://127.0.0.1:{args.port}/", flush=True)
    app = create_app(offline=args.offline)
    uvicorn.run(
        app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False, ws="websockets-sansio"
    )


if __name__ == "__main__":
    main()
