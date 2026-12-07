import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from app.config import POLL_INTERVAL_MINUTES
from app.database import SessionLocal, initialize_database
from app.ingestion.pipeline import IngestionPipeline

logger = logging.getLogger(__name__)


def start_scheduler() -> None:
    initialize_database()
    scheduler = BlockingScheduler()

    def poll() -> None:
        with SessionLocal() as session:
            result = IngestionPipeline().poll_and_process(session)
            logger.info("RSS ingestion finished: %s", result)

    poll()
    scheduler.add_job(
        poll, "interval", minutes=POLL_INTERVAL_MINUTES, id="rss-poller", max_instances=1,
        coalesce=True,
    )
    logger.info("RSS scheduler started; interval=%d minutes", POLL_INTERVAL_MINUTES)
    scheduler.start()