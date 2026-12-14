"""What the running services may do in the database.

The tables belong to the role that runs the migrations. The API and the worker have a role each,
with the rights listed here and no others. So whoever takes over one of them cannot change the
schema, the golden sets, or what only the other one writes.
"""

from collections.abc import Mapping

from sqlalchemy import Connection, text

API_ROLE = "rankwise_api"
WORKER_ROLE = "rankwise_worker"

type Rights = Mapping[str, str]

# The API takes submissions and reads everything else.
API_RIGHTS: Rights = {
    # For the health check.
    "alembic_version": "SELECT",
    "source": "SELECT, INSERT, UPDATE",
    "source_document": "SELECT, INSERT, UPDATE",
    "chunk": "SELECT",
    "eval_set": "SELECT",
    "eval_query": "SELECT",
    "experiment": "SELECT, INSERT",
    "experiment_result": "SELECT",
    "experiment_query_result": "SELECT",
    "experiment_comparison": "SELECT",
}

# The worker processes what was submitted.
WORKER_RIGHTS: Rights = {
    "source": "SELECT, UPDATE",
    "source_document": "SELECT, DELETE",
    "chunk": "SELECT, INSERT, DELETE",
    "eval_set": "SELECT",
    "eval_query": "SELECT",
    "experiment": "SELECT, UPDATE",
    "experiment_result": "INSERT",
    "experiment_query_result": "INSERT",
    "experiment_comparison": "INSERT",
}


def grant_access(
    connection: Connection, api_role: str = API_ROLE, worker_role: str = WORKER_ROLE
) -> None:
    """Give both roles exactly the rights above. Has to run as the owner, after the migrations."""
    quote = connection.dialect.identifier_preparer.quote
    for role, rights in ((api_role, API_RIGHTS), (worker_role, WORKER_RIGHTS)):
        name = quote(role)
        # Rights that an earlier version needed and this one does not.
        connection.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {name}"))
        for table, privileges in rights.items():
            connection.execute(text(f"GRANT {privileges} ON public.{table} TO {name}"))
    connection.execute(
        text(f"GRANT EXECUTE ON FUNCTION public.analyze_chunk() TO {quote(worker_role)}")
    )
