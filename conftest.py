import os

pytest_plugins = ("celery.contrib.pytest",)

# Tests run offline by default. Set NLP_LIVE_TESTS=1 to use the real services configured in `.env`.
# This has to happen here, before anything imports `nlp_pipeline.settings`.
if os.environ.get("NLP_LIVE_TESTS") != "1":
    os.environ.update(
        {
            "CELERY_BROKER_URL": "memory://",
            "OPENAI_API_KEY": "not-a-real-key",
            "SUPABASE_SERVICE_KEY": "not-a-real-key",
            "POSTGRES_DATABASE_PASSWORD": "",  # skips the connection check in `nlp_pipeline.db`
        }
    )
    os.environ.setdefault("USER", "test")
