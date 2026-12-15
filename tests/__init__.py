import os

# Route and service code reads settings lazily; give every test run a harmless
# default so no developer or CI machine needs a real .env file.  Authentication
# is off by default for tests; tests that exercise it opt in explicitly.
os.environ.setdefault("MONGODB_URI", "mongodb://localhost:27017")
os.environ.setdefault("AUTH_ENABLED", "false")
