import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./malta.db")
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-insecure-change-me")
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "./uploads")
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "8"))
