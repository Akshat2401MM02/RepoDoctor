import os

SECRET_KEY = os.environ["APP_SECRET_KEY"]
CACHE_TTL = int(os.environ["CACHE_TTL_SECONDS"])
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
