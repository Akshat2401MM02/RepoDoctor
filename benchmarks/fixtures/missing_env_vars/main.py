import config

def describe():
    return f"cache={config.CACHE_TTL}s log={config.LOG_LEVEL} secret_set={bool(config.SECRET_KEY)}"

if __name__ == "__main__":
    print(describe())
