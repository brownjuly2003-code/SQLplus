"""Transactional publication with stable drill contract checks."""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection

from sqlplus.app import ApiError, access_denied
from sqlplus.clock import rfc3339
from sqlplus.report_access import sees_report
from sqlplus.sessions import Principal


class PublishRetry(Exception):
    """The linked report set changed before its locks were acquired."""


class PublishCompatibility(Exception):
    def __init__(self, links: list[dict[str, str]]) -> None:
        super().__init__("incompatible publication contracts")
        self.links = links


def _conflict(error_class: str = "conflict") -> ApiError:
    message_key = (
        "idempotency.conflict"
        if error_class == "idempotency_conflict"
        else "resource.conflict"
    )
    return ApiError(409, error_class, "Конфликт", message_key)


async def _involved_ids(
    conn: AsyncConnection[Any], report_id: int, revision_id: int | None
) -> list[int]:
    rows = await (
        await conn.execute(
            "WITH involved_report AS MATERIALIZED ("
            "SELECT %s::bigint AS id UNION "
            "SELECT target_report_id FROM revision_link WHERE revision_id = %s "
            "UNION SELECT source.id FROM report source "
            "JOIN revision_link link ON link.revision_id = source.published_revision_id "
            "WHERE link.target_report_id = %s) "
            "SELECT id FROM involved_report ORDER BY id",
            (report_id, revision_id, report_id),
        )
    ).fetchall()
    return [int(row[0]) for row in rows]


def _result(
    *,
    report_id: int,
    revision_id: int,
    actor_id: int,
    event_id: int,
    at: Any,
    action: str = "publish",
) -> dict[str, Any]:
    return {
        "event_id": str(event_id),
        "report_id": str(report_id),
        "revision_id": str(revision_id),
        "action": action,
        "actor_id": str(actor_id),
        "at": rfc3339(at),
        "published_revision_id": str(revision_id) if action == "publish" else None,
    }


async def publish_revision(
    conn: AsyncConnection[Any],
    slug: str,
    principal: Principal,
    report_id: int,
    revision_id: int,
    key: str,
    note: str | None,
) -> dict[str, Any]:
    permitted = await (
        await conn.execute(
            "SELECT 1 FROM report r "
            "JOIN connection c ON c.id = r.connection_id AND c.is_active "
            "JOIN app_user actor ON actor.id = %(user_id)s AND actor.is_active "
            "WHERE r.id = %(report_id)s AND lower(r.slug) = lower(%(slug)s) "
            "AND EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
            "AND a.can_publish AND (a.user_id = actor.id OR a.role = actor.role)) "
            "AND EXISTS (SELECT 1 FROM connection_acl ca "
            "WHERE ca.connection_id = c.id AND ca.can_use "
            "AND (ca.user_id = actor.id OR ca.role = actor.role))",
            {
                "user_id": principal.user_id,
                "report_id": report_id,
                "slug": slug,
            },
        )
    ).fetchone()
    if permitted is None:
        raise access_denied()
    candidate = await (
        await conn.execute(
            "SELECT param_contract_hash FROM report_revision "
            "WHERE id = %s AND report_id = %s",
            (revision_id, report_id),
        )
    ).fetchone()
    if candidate is None:
        raise _conflict()

    involved = await _involved_ids(conn, report_id, revision_id)
    locked = await (
        await conn.execute(
            "SELECT id, published_revision_id FROM report "
            "WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            (involved,),
        )
    ).fetchall()
    if [int(row[0]) for row in locked] != involved or (
        await _involved_ids(conn, report_id, revision_id)
    ) != involved:
        raise PublishRetry()

    replay = await (
        await conn.execute(
            "SELECT id, revision_id, actor_id, at, note "
            "FROM publication_event WHERE report_id = %s "
            "AND action = 'publish' AND idempotency_key = %s",
            (report_id, key),
        )
    ).fetchone()
    if replay is not None:
        if int(replay[1]) != revision_id or replay[4] != note:
            raise _conflict("idempotency_conflict")
        return _result(
            report_id=report_id,
            revision_id=revision_id,
            actor_id=int(replay[2]),
            event_id=int(replay[0]),
            at=replay[3],
        )

    outgoing = await (
        await conn.execute(
            "SELECT target.slug, link.trigger_column, "
            + sees_report("target")
            + " FROM revision_link link "
            "JOIN report target ON target.id = link.target_report_id "
            "LEFT JOIN report_revision target_revision "
            "ON target_revision.id = target.published_revision_id "
            "AND target_revision.report_id = target.id "
            "WHERE link.revision_id = %(revision_id)s "
            "AND target_revision.param_contract_hash "
            "IS DISTINCT FROM link.target_param_contract_hash "
            "ORDER BY target.id, link.trigger_column",
            {
                "revision_id": revision_id,
                "user_id": principal.user_id,
                "role": principal.role,
            },
        )
    ).fetchall()
    incoming = await (
        await conn.execute(
            "SELECT source.slug, link.trigger_column, "
            + sees_report("source")
            + " FROM report source "
            "JOIN revision_link link ON link.revision_id = source.published_revision_id "
            "WHERE link.target_report_id = %(report_id)s "
            "AND link.target_param_contract_hash IS DISTINCT FROM %(hash)s "
            "ORDER BY source.id, link.trigger_column",
            {
                "report_id": report_id,
                "hash": candidate[0],
                "user_id": principal.user_id,
                "role": principal.role,
            },
        )
    ).fetchall()
    if outgoing or incoming:
        # A report the publisher does not see still blocks the publication,
        # but its slug and trigger column are not named.
        raise PublishCompatibility(
            [
                {"report_slug": str(slug), "trigger_column": str(trigger)}
                for slug, trigger, seen in (*outgoing, *incoming)
                if seen
            ]
        )

    old_revision = next(
        (
            int(row[1])
            for row in locked
            if int(row[0]) == report_id and row[1] is not None
        ),
        None,
    )
    if old_revision is not None:
        await conn.execute(
            "INSERT INTO publication_event (report_id, revision_id, action, "
            "actor_id, idempotency_key, note) "
            "VALUES (%s, %s, 'retire', %s, %s, 'replaced by publish')",
            (report_id, old_revision, principal.user_id, key),
        )
    await conn.execute(
        "UPDATE report SET published_revision_id = %s WHERE id = %s",
        (revision_id, report_id),
    )
    event = await (
        await conn.execute(
            "INSERT INTO publication_event (report_id, revision_id, action, "
            "actor_id, idempotency_key, note) "
            "VALUES (%s, %s, 'publish', %s, %s, %s) RETURNING id, at",
            (report_id, revision_id, principal.user_id, key, note),
        )
    ).fetchone()
    assert event is not None
    return _result(
        report_id=report_id,
        revision_id=revision_id,
        actor_id=principal.user_id,
        event_id=int(event[0]),
        at=event[1],
    )


async def retire_revision(
    conn: AsyncConnection[Any],
    slug: str,
    principal: Principal,
    report_id: int,
    revision_id: int,
    key: str,
    note: str | None,
) -> dict[str, Any]:
    permitted = await (
        await conn.execute(
            "SELECT 1 FROM report r "
            "JOIN connection c ON c.id = r.connection_id AND c.is_active "
            "JOIN app_user actor ON actor.id = %(user_id)s AND actor.is_active "
            "WHERE r.id = %(report_id)s AND lower(r.slug) = lower(%(slug)s) "
            "AND EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
            "AND a.can_publish AND (a.user_id = actor.id OR a.role = actor.role)) "
            "AND EXISTS (SELECT 1 FROM connection_acl ca "
            "WHERE ca.connection_id = c.id AND ca.can_use "
            "AND (ca.user_id = actor.id OR ca.role = actor.role))",
            {
                "user_id": principal.user_id,
                "report_id": report_id,
                "slug": slug,
            },
        )
    ).fetchone()
    if permitted is None:
        raise access_denied()

    current = await (
        await conn.execute(
            "SELECT published_revision_id FROM report WHERE id = %s", (report_id,)
        )
    ).fetchone()
    assert current is not None
    involved = await _involved_ids(conn, report_id, current[0])
    locked = await (
        await conn.execute(
            "SELECT id, published_revision_id FROM report "
            "WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            (involved,),
        )
    ).fetchall()
    if [int(row[0]) for row in locked] != involved:
        raise PublishRetry()
    locked_revision = next(row[1] for row in locked if int(row[0]) == report_id)
    if (await _involved_ids(conn, report_id, locked_revision)) != involved:
        raise PublishRetry()

    replay = await (
        await conn.execute(
            "SELECT id, revision_id, actor_id, at, note "
            "FROM publication_event WHERE report_id = %s "
            "AND action = 'retire' AND idempotency_key = %s",
            (report_id, key),
        )
    ).fetchone()
    if replay is not None:
        if int(replay[1]) != revision_id or replay[4] != note:
            raise _conflict("idempotency_conflict")
        return _result(
            report_id=report_id,
            revision_id=revision_id,
            actor_id=int(replay[2]),
            event_id=int(replay[0]),
            at=replay[3],
            action="retire",
        )

    if locked_revision is None or int(locked_revision) != revision_id:
        raise _conflict()
    event = await (
        await conn.execute(
            "INSERT INTO publication_event (report_id, revision_id, action, "
            "actor_id, idempotency_key, note) "
            "VALUES (%s, %s, 'retire', %s, %s, %s) RETURNING id, at",
            (report_id, revision_id, principal.user_id, key, note),
        )
    ).fetchone()
    assert event is not None
    await conn.execute(
        "UPDATE report SET published_revision_id = NULL WHERE id = %s", (report_id,)
    )
    return _result(
        report_id=report_id,
        revision_id=revision_id,
        actor_id=principal.user_id,
        event_id=int(event[0]),
        at=event[1],
        action="retire",
    )
