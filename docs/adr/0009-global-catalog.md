# ADR 0009 Global Catalog ownership and service templates

## Context

Business onboarding needs stable classification, specialization, and service
suggestions before tenant-specific services are available. Administrators
need to curate these choices independently of schema and deployment work.

## Decision

Catalog owns flat business categories, professions, and service templates in
PostgreSQL. Their optional many-to-many links carry advisory meaning. Each
row has a numeric internal ID and a stable public ASCII slug. Admin allows
creation, display edits, link edits, and deactivation under platform staff
permissions. Future apps can protect a catalog reference by primary key.

The starter taxonomy is published with an explicit, insert-only command.
It reports drift against existing seed expectations and rolls back on
conflict, preserving administrator-managed state and extra links. Schema
migrations install tables, constraints, and indexes independently.

Templates are global suggestions. Future tenant-owned services can copy
initial values and optionally retain protected template provenance. Their
pricing, duration, visibility, and staff eligibility belong to independently
maintained tenant data. Those models will extend the existing Catalog app.
Tenants will own membership and authorization.

## Consequences

Catalog can ship before Tenants and new choices appear through the public
API as soon as an administrator activates them. Existing references can
continue to resolve after deactivation. Identifier changes require explicit
replacement or retirement. Seed changes that disagree with curated values
require reconciliation. Exact duplicate English template names are prevented
in PostgreSQL, and duplicate service concepts remain an editorial concern.

[Catalog architecture](../architecture/catalog.md) · [Initialization runbook](../engineering/catalog-initialization.md)
