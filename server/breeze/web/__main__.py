"""python -m breeze.web --db data/breeze.db --config config/house.yaml"""

import argparse

import uvicorn

from .app import create_app


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/breeze.db")
    ap.add_argument("--config", default="config/house.yaml")
    ap.add_argument("--forecast-cache", default="data/forecast_cache.json")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()

    app = create_app(args.db, args.config, args.forecast_cache)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
