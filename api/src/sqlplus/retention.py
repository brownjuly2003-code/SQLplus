"""Bounded retention batches (DATA_MODEL Retention) for the route and the CLI."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

Entity = Literal["run", "session"]
ENTITIES: tuple[Entity, ...] = ("run", "session")


class RetentionPolicyMissing(Exception):
    """No retention_policy row for the entity: the purge fails closed."""


@dataclass(frozen=True)
class PurgeBatch:
    entity: Entity
    keep_days: int
    cutoff: datetime
    matched: int
    deleted: int
    has_more: bool


async def purge_batch(
    conn: Any, *, entity: Entity, batch_size: int, dry_run: bool, now: datetime
) -> PurgeBatch:
    """One batch inside the caller's transaction; the cutoff is fixed once."""
    # Only these server-owned SQL fragments can reach identifier positions.
    if entity == "run":
        table, key, expiry = "run", "trace_id", "finished_at"
        predicate = "status <> 'running' AND finished_at < %(cutoff)s"
    else:
        table, key = "session", "id"
        expiry = "LEAST(expires_at, idle_expires_at)"
        predicate = f"{expiry} < %(cutoff)s"
    cursor = await conn.execute(
        "SELECT keep_days FROM retention_policy WHERE entity=%s", (entity,)
    )
    policy = await cursor.fetchone()
    if policy is None:
        raise RetentionPolicyMissing(entity)
    keep_days = policy[0]
    cutoff = now - timedelta(days=keep_days)
    params = {"cutoff": cutoff, "limit": batch_size}
    locking = "" if dry_run else " FOR UPDATE SKIP LOCKED"
    cursor = await conn.execute(
        f"SELECT {key} FROM {table} WHERE {predicate} "
        f"ORDER BY {expiry}, {key} LIMIT %(limit)s{locking}",
        params,
    )
    selected = [row[0] for row in await cursor.fetchall()]
    deleted = 0
    if not dry_run and selected:
        cursor = await conn.execute(
            f"DELETE FROM {table} WHERE {key} = ANY(%s)", (selected,)
        )
        deleted = cursor.rowcount
    # Include locked eligible rows: another purge may remove them.
    cursor = await conn.execute(
        f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {predicate} "
        f"AND NOT ({key} = ANY(%(selected)s)))",
        {"cutoff": cutoff, "selected": selected},
    )
    has_more = (await cursor.fetchone())[0]
    return PurgeBatch(entity, keep_days, cutoff, len(selected), deleted, has_more)
