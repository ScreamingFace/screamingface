"""The ORM statement cache a PostgreSQL test leaves behind, cleared when the test ends.

FEATURE: Unit 6 prepared Router inputs: the PostgreSQL tests of the prepared path import
``orm_cache_cleared`` next to the ``world`` fixture.

WHY: Tortoise caches each model's compiled INSERT per connection NAME, and the PostgreSQL and
SQLite databases of one test process share that name. A later SQLite test that does not clear the
cache itself would reuse PostgreSQL's placeholders and fail ("SQL statements in progress"). The
base fixtures clear it only when they are set up, which guards only the tests that use them.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from tortoise.backends.base.executor import EXECUTOR_CACHE


@pytest.fixture(autouse=True)
def orm_cache_cleared() -> Iterator[None]:
    """Clear the cache after every test of a module that imports this fixture."""
    # INVARIANT: an autouse fixture is set up before the fixtures a test asks for and torn down
    # after them, so this runs once the module's PostgreSQL world has closed its connections.
    yield
    EXECUTOR_CACHE.clear()


__all__ = ["orm_cache_cleared"]
