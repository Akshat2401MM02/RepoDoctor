"""Maps Python import names to the PyPI distribution that provides them.

Most packages share a name with their import, but a long tail does not
(`import yaml` -> PyYAML). Getting this wrong is one of the most common reasons
naive agents "fix" a ModuleNotFoundError by installing the wrong thing.
"""
from __future__ import annotations

import re

IMPORT_TO_PACKAGE: dict[str, str] = {
    "yaml": "PyYAML",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "PIL": "Pillow",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "skimage": "scikit-image",
    "bs4": "beautifulsoup4",
    "jwt": "PyJWT",
    "jose": "python-jose",
    "multipart": "python-multipart",
    "magic": "python-magic",
    "Crypto": "pycryptodome",
    "OpenSSL": "pyOpenSSL",
    "psycopg2": "psycopg2-binary",
    "MySQLdb": "mysqlclient",
    "pymysql": "PyMySQL",
    "google.protobuf": "protobuf",
    "attr": "attrs",
    "serial": "pyserial",
    "usb": "pyusb",
    "zmq": "pyzmq",
    "gi": "PyGObject",
    "win32api": "pywin32",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "fitz": "PyMuPDF",
    "Levenshtein": "python-Levenshtein",
    "slugify": "python-slugify",
    "telegram": "python-telegram-bot",
    "discord": "discord.py",
    "socketio": "python-socketio",
    "engineio": "python-engineio",
    "flask_sqlalchemy": "Flask-SQLAlchemy",
    "flask_cors": "Flask-Cors",
    "flask_login": "Flask-Login",
    "flask_migrate": "Flask-Migrate",
    "flask_wtf": "Flask-WTF",
    "rest_framework": "djangorestframework",
    "corsheaders": "django-cors-headers",
    "environ": "django-environ",
    "pydantic_settings": "pydantic-settings",
    "jinja2": "Jinja2",
    "markdown": "Markdown",
    "lxml": "lxml",
    "Bio": "biopython",
    "github": "PyGithub",
    "git": "GitPython",
    "dns": "dnspython",
    "nacl": "PyNaCl",
    "ldap": "python-ldap",
    "kafka": "kafka-python",
    "factory": "factory-boy",
    "debug_toolbar": "django-debug-toolbar",
    "crispy_forms": "django-crispy-forms",
    "crispy_bootstrap5": "crispy-bootstrap5",
    "allauth": "django-allauth",
    "django_filters": "django-filter",
    "storages": "django-storages",
    "django_extensions": "django-extensions",
    "newspaper": "newspaper3k",
    "googleapiclient": "google-api-python-client",
    "google_auth_oauthlib": "google-auth-oauthlib",
    "speech_recognition": "SpeechRecognition",
    "telebot": "pyTelegramBotAPI",
    "win32com": "pywin32",
    "pythoncom": "pywin32",
    "Xlib": "python-xlib",
    "OpenGL": "PyOpenGL",
    "skbuild": "scikit-build",
    "sentence_transformers": "sentence-transformers",
    "llama_cpp": "llama-cpp-python",
    "dateparser": "dateparser",
    "decouple": "python-decouple",
    "socks": "PySocks",
    "websocket": "websocket-client",
    "pkg_resources": "setuptools",
    "setuptools": "setuptools",
    # Shims for stdlib modules removed in recent Python versions.
    "distutils": "setuptools",
    "imghdr": "standard-imghdr",
    "telnetlib": "standard-telnetlib",
    "cgi": "legacy-cgi",
}

# Imports that more than one distribution provides. Any of them declared means the import is declared:
# `import faiss` ships in faiss-cpu, never in the unrelated (and uninstallable) `faiss` project.
ALTERNATIVE_PROVIDERS: dict[str, tuple[str, ...]] = {
    "faiss": ("faiss-cpu", "faiss-gpu", "faiss-gpu-cu11", "faiss-gpu-cu12"),
    "cv2": ("opencv-python", "opencv-python-headless", "opencv-contrib-python", "opencv-contrib-python-headless"),
    "psycopg2": ("psycopg2-binary", "psycopg2"),
    "PIL": ("Pillow", "pillow-simd"),
    "Crypto": ("pycryptodome", "pycrypto"),
    "Cryptodome": ("pycryptodomex",),
    "magic": ("python-magic", "python-magic-bin"),
    "tensorflow": ("tensorflow", "tensorflow-cpu", "tensorflow-macos", "tensorflow-intel"),
    "jwt": ("PyJWT", "Flask-JWT-Extended", "djangorestframework-simplejwt"),
    "slugify": ("python-slugify", "unicode-slugify", "awesome-slugify"),
    "factory": ("factory-boy", "factory_boy"),
    "websocket": ("websocket-client",),
    "serial": ("pyserial",),
    "jose": ("python-jose",),
    "yaml": ("PyYAML",),
    "docx": ("python-docx", "docx2python"),
    "fitz": ("PyMuPDF", "pymupdf-fonts"),
    "sklearn": ("scikit-learn",),
    "telegram": ("python-telegram-bot",),
    "pymongo": ("pymongo", "motor"),
    "bson": ("pymongo",),
    "dotenv": ("python-dotenv",),
    "MySQLdb": ("mysqlclient",),
}

# Imports that a declared distribution's extra installs: `PyJWT[crypto]` brings `cryptography`.
EXTRA_PROVIDES: dict[str, dict[str, tuple[str, ...]]] = {
    "pyjwt": {"crypto": ("cryptography",)},
    "python-jose": {"cryptography": ("cryptography",)},
    "passlib": {"bcrypt": ("bcrypt",), "argon2": ("argon2",)},
    "pydantic": {"email": ("email_validator",)},
    "uvicorn": {"standard": ("uvloop", "httptools", "watchfiles", "websockets", "dotenv", "yaml")},
    "celery": {"redis": ("redis",)},
    "requests": {"socks": ("socks",)},
    "fastapi": {"all": ("jinja2", "multipart", "itsdangerous", "yaml", "ujson", "orjson", "email_validator", "uvicorn", "httpx"),
                "standard": ("jinja2", "multipart", "email_validator", "uvicorn", "httpx")},
    "sqlalchemy": {"asyncio": ("greenlet",)},
    "psycopg": {"binary": ("psycopg_binary",), "pool": ("psycopg_pool",)},
}

# Imports always installed by a declared framework: importing them directly works and is common
# (`from starlette.responses import ...` in a FastAPI app). Not declaring them is style, not breakage.
INSTALLED_WITH: dict[str, tuple[str, ...]] = {
    "starlette": ("fastapi",),
    "pydantic": ("fastapi", "sqlmodel", "pydantic-settings"),
    "pydantic_core": ("pydantic",),
    "werkzeug": ("flask",),
    "jinja2": ("flask",),
    "markupsafe": ("jinja2", "flask", "werkzeug"),
    "itsdangerous": ("flask",),
    "click": ("flask", "typer", "uvicorn", "celery"),
    "kombu": ("celery",),
    "billiard": ("celery",),
    "anyio": ("httpx", "starlette", "fastapi"),
    "httpcore": ("httpx",),
    "h11": ("uvicorn", "httpx"),
    "sqlalchemy": ("flask-sqlalchemy", "sqlmodel", "alembic"),
    "mako": ("alembic",),
    "numpy": ("pandas", "streamlit", "scipy", "scikit-learn", "matplotlib", "opencv-python", "opencv-python-headless", "torch",
              "tensorflow", "faiss-cpu", "sentence-transformers", "transformers"),
    "scipy": ("scikit-learn",),
    "joblib": ("scikit-learn",),
    "dateutil": ("pandas", "matplotlib", "celery", "botocore"),
    "pytz": ("pandas",),
    "six": ("python-dateutil",),
    "urllib3": ("requests", "botocore"),
    "certifi": ("requests", "httpx"),
    "idna": ("requests", "httpx"),
    "charset_normalizer": ("requests",),
    "botocore": ("boto3",),
    "typing_extensions": ("pydantic", "sqlalchemy", "fastapi"),
    "tqdm": ("transformers", "sentence-transformers", "huggingface-hub", "nltk"),
    "huggingface_hub": ("transformers", "sentence-transformers"),
    "transformers": ("sentence-transformers",),
    "torch": ("sentence-transformers",),
    "langchain_core": ("langchain", "langchain-community", "langchain-openai"),
    "altair": ("streamlit",),
    "pandas": ("streamlit",),
    "pyarrow": ("streamlit",),
    "pydeck": ("streamlit",),
    "nltk": ("newspaper3k",),
    "PIL": ("streamlit", "matplotlib", "newspaper3k"),
    "requests": ("streamlit", "newspaper3k", "langchain", "langchain-community"),
    "django": ("djangorestframework", "django-allauth", "django-debug-toolbar"),
    "flask": ("flask-sqlalchemy", "flask-login", "flask-cors", "flask-migrate", "flask-wtf"),
    "wtforms": ("flask-wtf",),
    "aiohttp": ("langchain-community",),
    "dns": ("email-validator",),
    "cryptography": ("pyopenssl", "paramiko"),
    "google.protobuf": ("grpcio-tools", "google-generativeai", "tensorflow"),
}

# Namespace packages: `google.generativeai` and `google.cloud.storage` are separate distributions.
NAMESPACE_PACKAGES = {"google", "azure", "backports", "jaraco", "zope", "sphinxcontrib"}

# Modules removed from the stdlib (PEP 594 / PEP 632); a ModuleNotFoundError for
# one of these is a Python-version problem, not a missing declaration.
REMOVED_STDLIB: dict[str, str] = {
    "distutils": "3.12",
    "imp": "3.12",
    "asynchat": "3.12",
    "asyncore": "3.12",
    "smtpd": "3.12",
    "imghdr": "3.13",
    "cgi": "3.13",
    "cgitb": "3.13",
    "telnetlib": "3.13",
    "pipes": "3.13",
    "crypt": "3.13",
}

# Packages that are tooling, provided by the harness rather than declared.
HARNESS_PROVIDED = {"pytest", "_pytest", "pip", "setuptools", "wheel", "pkg_resources"}


def import_key(module: str) -> str:
    """The part of a dotted import that names a distribution: the top level, or more for namespace packages."""
    parts = module.split(".")
    if parts[0] not in NAMESPACE_PACKAGES or len(parts) == 1:
        return parts[0]
    depth = 3 if parts[:2] in (["google", "cloud"], ["azure", "mgmt"]) and len(parts) > 2 else 2
    return ".".join(parts[:depth])


def package_for_import(module: str) -> str:
    key = import_key(module)
    for name in (module, key, key.split(".")[0]):
        if name in IMPORT_TO_PACKAGE:
            return IMPORT_TO_PACKAGE[name]
    return key.replace(".", "-").replace("_", "-")


def providers_for_import(module: str) -> list[str]:
    """Every distribution known to provide `module`, the default one first."""
    key = import_key(module)
    names = [package_for_import(module), *ALTERNATIVE_PROVIDERS.get(key, ()), *ALTERNATIVE_PROVIDERS.get(module, ())]
    return list(dict.fromkeys(names))


def declared_provider(module: str, declared: dict[str, str] | set[str] | list[str],
                      declared_extras: dict[str, set[str]] | None = None) -> str | None:
    """The declared distribution that makes `import module` work, or None.

    Counts a direct provider (faiss-cpu for faiss), an extra of a declared distribution (PyJWT[crypto] for
    cryptography), and a framework that always installs it (fastapi for starlette). `declared` holds
    PEP 503-normalised names; `declared_extras` maps them to the extras requested.
    """
    norm = {normalize(d) for d in declared}
    key = import_key(module)
    for pkg in [*providers_for_import(module), key.replace(".", "-")]:
        if normalize(pkg) in norm:
            return pkg
    if key.split(".")[0] in NAMESPACE_PACKAGES and len(key.split(".")) == 1:
        # `from google import genai`: any google-* distribution provides the namespace.
        hit = next((d for d in sorted(norm) if d.startswith(f"{key}-")), None)
        if hit:
            return hit
    for dist, extras in (declared_extras or {}).items():
        for extra in extras:
            if key in EXTRA_PROVIDES.get(normalize(dist), {}).get(extra.lower(), ()):
                return f"{dist}[{extra}]"
    for framework in INSTALLED_WITH.get(key, ()):
        if normalize(framework) in norm:
            return framework
    return None


def normalize(name: str) -> str:
    """PEP 503 normalisation."""
    return re.sub(r"[-_.]+", "-", name).lower()
