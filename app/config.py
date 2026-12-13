from pathlib import Path
import os

from dotenv import load_dotenv


# Project directories
BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent


# Load environment variables
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BASE_DIR / ".env", override=False)


# MongoDB configuration
MONGODB_URI = os.getenv("MONGODB_URI")


if not MONGODB_URI:
    raise RuntimeError(
        "MONGODB_URI is missing. Check your .env file."
    )


# File upload configuration
ALLOWED_EXTENSIONS = {".pdf", ".txt"}

MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024

UPLOAD_DIR = PROJECT_ROOT / "uploads"