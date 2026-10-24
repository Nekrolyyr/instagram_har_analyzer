"""``export --format viewer``: a precomputed 3D network bundle for the netview web application.

The pipeline (``pipeline.run``) builds a user–user graph from the dataset, absorbs leaves into their
only neighbour, maps the communities of an ``analyze communities`` run onto the visible nodes,
computes community sentiment and overlap, lays everything out in 3D (community placement →
ForceAtlas2 → overlap removal), derives activation times and per-media reach, and writes one
SQLite file whose hot data are typed-array BLOBs. See NETWORK_VIEWER_PLAN.md in the viewer repo.
"""

SCHEMA_VERSION = 1
