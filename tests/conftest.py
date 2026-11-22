from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")  # per TEST_DATABASE_URL
except ImportError:
    pass
