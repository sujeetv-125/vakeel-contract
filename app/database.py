from pymongo import MongoClient

from app.config import MONGODB_URI


if not MONGODB_URI:
    raise RuntimeError("MONGODB_URI is not configured")


client = MongoClient(
    MONGODB_URI,
    serverSelectionTimeoutMS=5000
)

db = client["mydb"]


# Collections
contracts_collection = db["contracts"]
analysis_collection = db["analysis"]


def init_db():
    """Verify MongoDB connection and create indexes."""

    # Verify connection
    client.admin.command("ping")

    # Create indexes
    contracts_collection.create_index("filename")

    analysis_collection.create_index("contract_id")

    print("MongoDB connected successfully.")


def close_db():
    """Close MongoDB connection."""

    client.close()