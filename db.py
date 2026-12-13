"""
One MongoDB connection for the whole app.

MONGO_URI=mongodb+srv://…   a real cluster (production)
MONGO_URI=mongomock://      an in-memory database, for a demo or tests with no
                            cluster. Data lasts only while the process runs, so
                            start the app with SEED_ON_START=true to fill it.
"""

import logging
import os

logger = logging.getLogger(__name__)

DB_NAME = os.getenv("MONGO_DB_NAME", "eagleeye")
_client = None
_failed = False


def get_db():
    """The database, or None when it is not configured or unreachable."""
    global _client, _failed
    if _failed:
        return None
    if _client is None:
        # No MONGO_URI: run on the in-memory database, so the demo works out of the box.
        uri = os.getenv("MONGO_URI", "") or "mongomock://"
        try:
            if uri.startswith("mongomock://"):
                import mongomock
                import mongomock.gridfs
                mongomock.gridfs.enable_gridfs_integration()
                _client = mongomock.MongoClient()
                logger.info("🧪 Using the in-memory database (mongomock)")
            else:
                from pymongo import MongoClient
                from pymongo.server_api import ServerApi
                _client = MongoClient(uri, server_api=ServerApi("1"))
                _client.admin.command("ping")
                logger.info(f"✅ Connected to MongoDB (db: {DB_NAME})")
        except Exception as e:
            logger.error(f"❌ MongoDB connection failed: {e}")
            _failed = True
            return None
    return _client.get_database(DB_NAME)
