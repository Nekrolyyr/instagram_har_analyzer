"""Central configuration: paths, pipeline versions and normalisation key lists."""

from dataclasses import dataclass, field
from pathlib import Path

# Bump when the parsing / hashing logic changes so frames can be re-ingested.
INGEST_VERSION = 2   # 2: frame_sightings + viewers tables
# Bump when rules change in a way that requires re-filtering.
FILTER_VERSION = 5   # 5: RELATED_ACCOUNTS disabled (dropped) again

# Request variable keys that do not change the meaning of a call.
VOLATILE_VARIABLE_PREFIXES = ("__relay_internal__pv__",)
VOLATILE_VARIABLE_KEYS = frozenset({
    "device_id", "device_id_for_iris_subscription", "fb_dtsg", "jazoest", "lsd",
    "__req", "__s", "__hsi", "__dyn", "__csr", "__rev", "__spin_r", "__spin_b",
    "__spin_t", "__comet_req", "__a", "__user", "__hs", "__ccg", "dpr",
})
# Response keys that change on every fetch without carrying data.
VOLATILE_RESPONSE_KEYS = frozenset({
    "extensions", "organic_tracking_token", "logging_info_token", "__token",
    "client_cache_key", "mezql_token", "follow_ranking_token", "video_dash_manifest",
    "status",
})


@dataclass(frozen=True)
class Paths:
    root: Path = field(default_factory=Path.cwd)

    @property
    def source(self) -> Path:
        return self.root / "source"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def frames_db(self) -> Path:
        return self.data / "01_frames.sqlite"

    @property
    def filtered_db(self) -> Path:
        return self.data / "02_filtered.sqlite"

    @property
    def dataset_db(self) -> Path:
        return self.data / "03_dataset.sqlite"

    @property
    def export(self) -> Path:
        return self.data / "export"

    @property
    def whitelist(self) -> Path:
        return self.root / "post_whitelist.txt"

    @property
    def analysis_db(self) -> Path:
        return self.data / "04_analysis.sqlite"
