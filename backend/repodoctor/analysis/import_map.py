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
    "pkg_resources": "setuptools",
    "setuptools": "setuptools",
    # Shims for stdlib modules removed in recent Python versions.
    "distutils": "setuptools",
    "imghdr": "standard-imghdr",
    "telnetlib": "standard-telnetlib",
    "cgi": "legacy-cgi",
}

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


def package_for_import(module: str) -> str:
    top = module.split(".")[0]
    if module in IMPORT_TO_PACKAGE:
        return IMPORT_TO_PACKAGE[module]
    return IMPORT_TO_PACKAGE.get(top, top.replace("_", "-"))


def normalize(name: str) -> str:
    """PEP 503 normalisation."""
    return re.sub(r"[-_.]+", "-", name).lower()
