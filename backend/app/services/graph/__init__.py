"""The rulebook graph: a derived, read-only copy of the guideline links and concepts in Neo4j.

The files in ``data/sources`` are the source of truth; ``rebuild`` copies them into Neo4j. The
guideline assistant reads the copy through ``Neo4jLinks`` and uses the same links from memory when
Neo4j is not set up or does not answer. This is the only package that imports ``neo4j``.
"""
