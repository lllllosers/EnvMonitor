from alembic import context

from envmonitor.models import Base

# The CLI checks the profile and supplies a verified, transactional connection.
context.configure(connection=context.config.attributes["connection"], target_metadata=Base.metadata)
with context.begin_transaction():
    context.run_migrations()
