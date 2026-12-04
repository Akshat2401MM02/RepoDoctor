import os

SECRET_KEY = os.environ["SERVICE_SECRET_KEY"]
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./service.db")
PORT = int(os.getenv("PORT", "8040"))
