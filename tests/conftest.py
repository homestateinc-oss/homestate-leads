import os
import pytest

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ADMIN_PASSWORD"] = "test-pass"
os.environ["COMPANY_POSTAL_ADDRESS"] = "1 Test St, Rockville, MD 20850"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("SLACK_WEBHOOK_URL", None)


@pytest.fixture
def s(tmp_path):
    from homestate import db
    from homestate.leads import sync_territories
    db._engine = None
    db.init_db(f"sqlite:///{tmp_path}/t.db")
    sess = db.SessionLocal()
    sync_territories(sess)
    yield sess
    sess.close()
