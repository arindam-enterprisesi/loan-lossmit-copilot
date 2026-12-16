"""Reads the replicated SAP database (held in another project's Supabase) for the copilot.

``connection`` checks that the replica can be reached and which SAP tables can be read with the
publishable key. Later steps copy the rows into schema ``sap`` and link them to the common layer.
Only this package writes to schema ``sap`` (CLAUDE.md folder rules; a test enforces it).
"""
