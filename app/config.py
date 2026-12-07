from pathlib import Path
import os

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
POLICY_DIR = DATA_DIR / "policies"
LOG_DIR = BASE_DIR / "logs"
for directory in (RAW_DIR, POLICY_DIR):
    directory.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'regulatory.db'}")
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "regulatory_chunks")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
RAGAS_EMBEDDING_MODEL = os.getenv("RAGAS_EMBEDDING_MODEL", "nomic-embed-text")
EMBEDDING_BACKEND = os.getenv("EMBEDDING_BACKEND", "hash").lower()
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
RERANKER_MODEL = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-base")
POLL_INTERVAL_MINUTES = int(os.getenv("POLL_INTERVAL_MINUTES", "30"))
REQUEST_TIMEOUT_SECONDS = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
MAX_DOCUMENT_BYTES = int(os.getenv("MAX_DOCUMENT_BYTES", str(25 * 1024 * 1024)))
AUTO_POLL_ON_START = os.getenv("AUTO_POLL_ON_START", "false").lower() == "true"
USER_AGENT = "RegulatoryRAGAssistant/1.0 (compliance research)"
RSS_FEEDS = {
    "RBI": os.getenv("RBI_RSS_URL", "https://rbi.org.in/notifications_rss.xml"),
    "SEBI": os.getenv("SEBI_RSS_URL", "https://www.sebi.gov.in/sebirss.xml"),
}