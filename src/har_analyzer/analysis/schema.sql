-- Analysis results (data/04_analysis.sqlite). Unlike 03_dataset.sqlite this database is never
-- rebuilt: results accumulate across runs. Keys are Instagram ids, which are stable across rebuilds.

CREATE TABLE IF NOT EXISTS analysis_runs (
    run_id           INTEGER PRIMARY KEY,
    kind             TEXT NOT NULL,      -- comments | communities | activation
    started_at       TEXT,
    finished_at      TEXT,
    params           TEXT,               -- JSON: effective config + CLI arguments
    summary          TEXT,               -- JSON: counts written by the run
    dataset_built_at TEXT,               -- build_info.built_at of the dataset the run used
    whitelist_sha256 TEXT
);

-- ---------------------------------------------------------------- comments
CREATE TABLE IF NOT EXISTS prompts (
    prompt_hash  TEXT PRIMARY KEY,
    dimension    TEXT NOT NULL,
    template     TEXT NOT NULL,
    settings     TEXT,                   -- JSON: llm settings that influence the answer
    first_used_at TEXT,
    last_used_at TEXT
);

CREATE TABLE IF NOT EXISTS comment_ratings (
    comment_pk   TEXT NOT NULL,
    dimension    TEXT NOT NULL,          -- sentiment | relevance | relevance_parent
    prompt_hash  TEXT NOT NULL,
    score        REAL,                   -- -5 … 5 (decimals with scoring = expected); NULL = skipped or error
    status       TEXT NOT NULL,          -- ok | skipped | error
    raw_output   TEXT,
    elapsed_ms   INTEGER,
    run_id       INTEGER,
    PRIMARY KEY (comment_pk, dimension, prompt_hash)
);

-- One row per comment with the score of the most recently used prompt of each dimension.
CREATE VIEW IF NOT EXISTS v_comment_scores AS
WITH current_prompts AS (
    SELECT dimension, prompt_hash FROM prompts p
     WHERE last_used_at = (SELECT MAX(last_used_at) FROM prompts q WHERE q.dimension = p.dimension)
)
SELECT r.comment_pk,
       MAX(CASE WHEN r.dimension = 'sentiment' THEN r.score END)        AS sentiment,
       MAX(CASE WHEN r.dimension = 'relevance' THEN r.score END)        AS relevance,
       MAX(CASE WHEN r.dimension = 'relevance_parent' THEN r.score END) AS relevance_parent
  FROM comment_ratings r JOIN current_prompts c USING (dimension, prompt_hash)
 GROUP BY r.comment_pk;

-- ---------------------------------------------------------------- communities
CREATE TABLE IF NOT EXISTS community_membership (
    run_id          INTEGER NOT NULL,
    user_id         TEXT NOT NULL,
    community_id    INTEGER,             -- NULL = unclustered (no partner above the threshold / group too small)
    degree          INTEGER,             -- similarity edges at or above the threshold
    mean_similarity REAL,
    n_features      INTEGER,
    absorbed_via    TEXT,                -- user_id of the only neighbour whose community a leaf took (NULL: own)
    PRIMARY KEY (run_id, user_id)
);

CREATE TABLE IF NOT EXISTS community_summary (
    run_id        INTEGER NOT NULL,
    community_id  INTEGER NOT NULL,
    size          INTEGER,
    density       REAL,                  -- share of member pairs above the threshold
    mean_similarity REAL,
    mean_sentiment REAL,                 -- mean comment sentiment of the members (if rated)
    top_features  TEXT,                  -- JSON: shared features, resolved to names
    top_users     TEXT,                  -- JSON: usernames with the most similarity edges
    n_absorbed    INTEGER,               -- leaves added through their only neighbour (not in size)
    PRIMARY KEY (run_id, community_id)
);

-- Names given to the communities of a run by the LLM ('analyze name-communities').
CREATE TABLE IF NOT EXISTS community_names (
    run_id        INTEGER NOT NULL,      -- the communities run
    community_id  INTEGER NOT NULL,
    name          TEXT,                  -- NULL = no usable answer (status error)
    status        TEXT NOT NULL,         -- ok | error
    raw_output    TEXT,
    prompt_hash   TEXT,
    model_label   TEXT,
    named_at      TEXT,
    PRIMARY KEY (run_id, community_id)
);

CREATE TABLE IF NOT EXISTS similarity_edges (
    run_id  INTEGER NOT NULL,
    user_a  TEXT NOT NULL,
    user_b  TEXT NOT NULL,
    cosine  REAL NOT NULL,
    PRIMARY KEY (run_id, user_a, user_b)
);

-- ---------------------------------------------------------------- activation
CREATE TABLE IF NOT EXISTS activation_seeds (
    run_id          INTEGER NOT NULL,
    seed_definition TEXT NOT NULL,       -- e.g. 'owner:globalsumudflotilla' or 'media:AbC,DeF' or 'all'
    media_pk        TEXT NOT NULL,
    PRIMARY KEY (run_id, media_pk)
);

CREATE TABLE IF NOT EXISTS activation_results (
    run_id  INTEGER NOT NULL,
    seed    TEXT NOT NULL,               -- '*' = whole seed set, else media_pk (--per-post)
    metric  TEXT NOT NULL,
    value   REAL,
    PRIMARY KEY (run_id, seed, metric)
);

CREATE TABLE IF NOT EXISTS activation_users (
    run_id    INTEGER NOT NULL,
    seed      TEXT NOT NULL,
    user_id   TEXT NOT NULL,
    level     INTEGER NOT NULL,          -- 0 = owner audience, 1 = primary, 2 = secondary
    via_count INTEGER,                   -- level 2: number of primary users followed
    in_owner_audience INTEGER,           -- levels 1 and 2: also follows an author
    PRIMARY KEY (run_id, seed, user_id, level)
);
