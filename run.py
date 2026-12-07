import argparse
import logging

import uvicorn

from app.database import SessionLocal, initialize_database
from app.ingestion.pipeline import IngestionPipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="RBI + SEBI Regulatory RAG Assistant")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("api", help="run FastAPI")
    commands.add_parser("poll", help="poll official feeds once")
    commands.add_parser("scheduler", help="poll feeds on a configured interval")
    index = commands.add_parser("index", help="index a local PDF, HTML, or text file")
    index.add_argument("path")
    index.add_argument("--authority", choices=("RBI", "SEBI"), required=True)
    index.add_argument("--title", required=True)
    index.add_argument(
        "--status",
        choices=("unknown", "active", "amended", "repealed", "superseded"),
        default="unknown",
    )
    args = parser.parse_args()
    if args.command is None:
        args.command = "api"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    initialize_database()
    if args.command == "api":
        uvicorn.run("app.api.main:app", host="127.0.0.1", port=8000, reload=False)
    elif args.command == "poll":
        with SessionLocal() as session:
            print(IngestionPipeline().poll_and_process(session))
    elif args.command == "scheduler":
        from app.ingestion.scheduler import start_scheduler

        start_scheduler()
    else:
        with SessionLocal() as session:
            document = IngestionPipeline().index_local_file(
                session, args.path, args.authority, args.title, args.status
            )
            print(f"Indexed {document.title} ({document.id}) with status {document.status}")


if __name__ == "__main__":
    main()