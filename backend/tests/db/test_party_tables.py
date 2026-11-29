"""The common layer's party tables (migration 0017): tenants, parties, identifiers, addresses.

One canonical row per borrower or business partner, shared by the SAP replica and the copilot. An
SAP partner number is only unique inside its SAP client, so an identity carries a ``scope``.
"""

from __future__ import annotations

import uuid
from datetime import date

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error


async def _columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = await conn.execute(
        sa.text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t "
            "AND column_name <> 'tenant_id'"
        ),
        {"t": table},
    )
    return {r[0] for r in rows}


async def _party(
    conn: AsyncConnection, name: str = "Alex Smith", kind: str = "individual"
) -> uuid.UUID:
    result = await conn.execute(
        sa.text("INSERT INTO parties (party_type, full_name) VALUES (:k, :n) RETURNING id"),
        {"k": kind, "n": name},
    )
    return result.scalar_one()


async def _identifier(
    conn: AsyncConnection, party: uuid.UUID, value: str, scope: str = "100"
) -> None:
    await conn.execute(
        sa.text(
            "INSERT INTO party_identifiers "
            "(party_id, source_system, source_table, identifier_type, scope, identifier_value) "
            "VALUES (:p, 'sap-demo', 'BUT000', 'sap_partner', :s, :v)"
        ),
        {"p": party, "s": scope, "v": value},
    )


async def test_the_tables_have_the_documented_columns(conn: AsyncConnection) -> None:
    expected = {
        "tenants": "id name created_at",
        "parties": (
            "id party_type first_name last_name full_name date_of_birth created_by "
            "updated_by created_at updated_at"
        ),
        "party_identifiers": (
            "id party_id source_system source_table source_record_key identifier_type scope "
            "identifier_value created_at"
        ),
        "party_addresses": (
            "id party_id address_type address_line_1 address_line_2 city state postal_code "
            "country_code valid_from valid_to source_system source_table source_record_key "
            "created_at"
        ),
    }
    for table, columns in expected.items():
        assert await _columns(conn, table) == set(columns.split()), table


async def test_a_tenant_has_a_unique_non_blank_name(conn: AsyncConnection) -> None:
    await conn.execute(sa.text("INSERT INTO tenants (name) VALUES ('Sample Lender')"))
    await expect_db_error(conn, "INSERT INTO tenants (name) VALUES ('Sample Lender')")
    await expect_db_error(conn, "INSERT INTO tenants (name) VALUES ('   ')")


async def test_a_party_is_an_individual_organization_or_group_with_a_name(
    conn: AsyncConnection,
) -> None:
    for kind in ("individual", "organization", "group"):
        await _party(conn, f"Name {kind}", kind)
    await expect_db_error(
        conn, "INSERT INTO parties (party_type, full_name) VALUES ('robot', 'Nobody')"
    )
    await expect_db_error(
        conn, "INSERT INTO parties (party_type, full_name) VALUES ('individual', '  ')"
    )
    row = (
        await conn.execute(sa.text("SELECT updated_at IS NOT NULL AS u FROM parties LIMIT 1"))
    ).one()
    assert row.u is True


async def test_a_party_can_belong_to_a_tenant_that_cannot_then_be_deleted(
    conn: AsyncConnection,
) -> None:
    tenant = (
        await conn.execute(sa.text("INSERT INTO tenants (name) VALUES ('T1') RETURNING id"))
    ).scalar_one()
    await conn.execute(
        sa.text(
            "INSERT INTO parties (tenant_id, party_type, full_name) VALUES (:t, 'individual', 'A')"
        ),
        {"t": tenant},
    )
    await expect_db_error(conn, "DELETE FROM tenants WHERE id = :t", t=tenant)
    await expect_db_error(
        conn,
        "INSERT INTO parties (tenant_id, party_type, full_name) "
        "VALUES (gen_random_uuid(), 'individual', 'B')",
    )


async def test_the_same_source_id_never_maps_to_two_parties(conn: AsyncConnection) -> None:
    """Doc test 3: the same SAP partner imported again must not create a second party."""
    alex = await _party(conn, "Alex Smith")
    other = await _party(conn, "Someone Else")
    await _identifier(conn, alex, "1000000123")
    await expect_db_error(  # same client, same partner number: a duplicate identity
        conn,
        "INSERT INTO party_identifiers "
        "(party_id, source_system, identifier_type, scope, identifier_value) "
        "VALUES (:p, 'sap-demo', 'sap_partner', '100', '1000000123')",
        p=other,
    )


async def test_the_same_partner_number_in_another_client_is_another_identity(
    conn: AsyncConnection,
) -> None:
    alex = await _party(conn, "Alex Smith")
    other = await _party(conn, "Alexandra Smythe")
    await _identifier(conn, alex, "1000000123", scope="100")
    await _identifier(conn, other, "1000000123", scope="200")  # client 200: a different person
    count = (await conn.execute(sa.text("SELECT count(*) FROM party_identifiers"))).scalar_one()
    assert count == 2


async def test_one_party_can_carry_several_identifiers_and_a_source_key(
    conn: AsyncConnection,
) -> None:
    alex = await _party(conn)
    await _identifier(conn, alex, "1000000123")
    await conn.execute(
        sa.text(
            "INSERT INTO party_identifiers (party_id, source_system, source_table, "
            "source_record_key, identifier_type, scope, identifier_value) VALUES "
            "(:p, 'sap-demo', 'BUT000', CAST(:k AS jsonb), 'sap_partner_key', '', 'x')"
        ),
        {"p": alex, "k": '{"client": "100", "partner": "1000000123"}'},
    )
    await expect_db_error(  # the key is a JSON object, never a bare value
        conn,
        "INSERT INTO party_identifiers (party_id, source_system, source_record_key, "
        "identifier_type, identifier_value) VALUES (:p, 's', CAST('[1]' AS jsonb), 't', 'v')",
        p=alex,
    )


async def test_a_party_with_identifiers_or_addresses_cannot_be_deleted(
    conn: AsyncConnection,
) -> None:
    alex = await _party(conn)
    await _identifier(conn, alex, "1000000123")
    await conn.execute(
        sa.text("INSERT INTO party_addresses (party_id, address_type) VALUES (:p, 'standard')"),
        {"p": alex},
    )
    await expect_db_error(conn, "DELETE FROM parties WHERE id = :p", p=alex)


async def test_an_address_has_a_country_code_and_valid_dates_in_order(
    conn: AsyncConnection,
) -> None:
    alex = await _party(conn)
    insert = (
        "INSERT INTO party_addresses (party_id, address_type, country_code, valid_from, valid_to) "
        "VALUES (:p, 'standard', :c, :f, :t)"
    )
    ok: dict[str, object] = {
        "p": alex,
        "c": "US",
        "f": date(2026, 1, 1),
        "t": date(9999, 12, 31),
    }
    await conn.execute(sa.text(insert), ok)
    for bad in (
        {**ok, "c": "us"},  # upper case only
        {**ok, "c": "U"},
        {**ok, "f": date(2026, 6, 1), "t": date(2026, 1, 1)},  # ends before it starts
    ):
        await expect_db_error(conn, insert, **bad)
