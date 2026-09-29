-- Stage 3 dataset. Rebuilt from scratch on every run (deterministic from stage 2).
-- Instagram ids are stored as TEXT: they exceed the 2^53 range of JSON / JS numbers.

DROP VIEW IF EXISTS v_profile;
DROP VIEW IF EXISTS v_media;
DROP VIEW IF EXISTS v_coverage;
DROP TABLE IF EXISTS users;
DROP TABLE IF EXISTS username_history;
DROP TABLE IF EXISTS media;
DROP TABLE IF EXISTS comments;
DROP TABLE IF EXISTS follows;
DROP TABLE IF EXISTS likes;
DROP TABLE IF EXISTS reposts;
DROP TABLE IF EXISTS media_authors;
DROP TABLE IF EXISTS media_tags;
DROP TABLE IF EXISTS related_accounts;
DROP TABLE IF EXISTS pending_username_likes;
DROP TABLE IF EXISTS unresolved_usernames;
DROP TABLE IF EXISTS extract_errors;
DROP TABLE IF EXISTS build_info;

-- ---------------------------------------------------------------- nodes
CREATE TABLE users (
    user_id          TEXT PRIMARY KEY,
    username         TEXT,
    full_name        TEXT,
    biography        TEXT,
    external_url     TEXT,
    is_verified      INTEGER,
    is_private       INTEGER,
    account_type     INTEGER,
    category         TEXT,
    follower_count   INTEGER,
    following_count  INTEGER,
    media_count      INTEGER,
    fbid_v2          TEXT,
    profile_fetched  INTEGER NOT NULL DEFAULT 0,   -- 1 = full profile header was captured
    first_seen       TEXT,
    last_seen        TEXT,
    source_frame_id  TEXT
);
CREATE INDEX ix_users_username ON users(username);

CREATE TABLE username_history (
    user_id  TEXT NOT NULL,
    username TEXT NOT NULL,
    seen_at  TEXT,
    PRIMARY KEY (user_id, username)
);

CREATE TABLE media (
    media_pk        TEXT PRIMARY KEY,
    code            TEXT,                -- shortcode, URL https://www.instagram.com/p/{code}/
    owner_id        TEXT,
    kind            TEXT,                -- post | reel | carousel | story
    product_type    TEXT,
    media_type      INTEGER,
    taken_at        INTEGER,             -- unix seconds
    caption         TEXT,
    like_count      INTEGER,
    comment_count   INTEGER,
    repost_count    INTEGER,
    view_count      INTEGER,
    location_pk     TEXT,
    location_name   TEXT,
    lat             REAL,
    lng             REAL,
    first_seen      TEXT,
    last_seen       TEXT,
    source_frame_id TEXT
);
CREATE INDEX ix_media_owner ON media(owner_id);
CREATE INDEX ix_media_code ON media(code);

CREATE TABLE comments (
    comment_pk          TEXT PRIMARY KEY,
    media_pk            TEXT,
    user_id             TEXT,
    parent_comment_pk   TEXT,            -- NULL = top level comment, else reply
    text                TEXT,
    created_at          INTEGER,
    like_count          INTEGER,
    child_comment_count INTEGER,
    first_seen          TEXT,
    last_seen           TEXT,
    source_frame_id     TEXT
);
CREATE INDEX ix_comments_media ON comments(media_pk);
CREATE INDEX ix_comments_user ON comments(user_id);

-- ---------------------------------------------------------------- edges
CREATE TABLE follows (
    follower_id     TEXT NOT NULL,
    followee_id     TEXT NOT NULL,
    source          TEXT,                -- followers_list | following_list
    first_seen      TEXT,
    last_seen       TEXT,
    source_frame_id TEXT,
    PRIMARY KEY (follower_id, followee_id)
);
CREATE INDEX ix_follows_followee ON follows(followee_id);

CREATE TABLE likes (
    media_pk        TEXT NOT NULL,
    user_id         TEXT NOT NULL,
    source          TEXT,                -- likers | facepile | top_likers
    first_seen      TEXT,
    last_seen       TEXT,
    source_frame_id TEXT,
    PRIMARY KEY (media_pk, user_id)
);
CREATE INDEX ix_likes_user ON likes(user_id);

CREATE TABLE reposts (
    media_pk        TEXT NOT NULL,
    user_id         TEXT NOT NULL,
    first_seen      TEXT,
    last_seen       TEXT,
    source_frame_id TEXT,
    PRIMARY KEY (media_pk, user_id)
);
CREATE INDEX ix_reposts_user ON reposts(user_id);

CREATE TABLE media_authors (
    media_pk TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    role     TEXT NOT NULL,              -- owner | coauthor
    PRIMARY KEY (media_pk, user_id)
);
CREATE INDEX ix_media_authors_user ON media_authors(user_id);

CREATE TABLE media_tags (                -- users tagged in a post
    media_pk TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    PRIMARY KEY (media_pk, user_id)
);

CREATE TABLE related_accounts (          -- Instagram "suggested / related" accounts of a profile
    user_id         TEXT NOT NULL,
    related_user_id TEXT NOT NULL,
    first_seen      TEXT,
    PRIMARY KEY (user_id, related_user_id)
);

-- ---------------------------------------------------------------- bookkeeping
CREATE TABLE pending_username_likes (    -- top_likers only carry usernames
    media_pk        TEXT NOT NULL,
    username        TEXT NOT NULL,
    seen_at         TEXT,
    source_frame_id TEXT,
    PRIMARY KEY (media_pk, username)
);
CREATE TABLE unresolved_usernames (
    username TEXT PRIMARY KEY,
    occurrences INTEGER
);
CREATE TABLE extract_errors (
    frame_id TEXT, rule_id TEXT, api_name TEXT, error TEXT
);
CREATE TABLE build_info (key TEXT PRIMARY KEY, value TEXT);

-- ---------------------------------------------------------------- row based views
CREATE VIEW v_profile AS
SELECT u.*,
    (SELECT json_group_array(f.follower_id) FROM follows f WHERE f.followee_id = u.user_id) AS follower_ids,
    (SELECT json_group_array(f.followee_id) FROM follows f WHERE f.follower_id = u.user_id) AS follows_ids,
    (SELECT json_group_array(r.media_pk)   FROM reposts r WHERE r.user_id = u.user_id)      AS repost_media_ids,
    (SELECT json_group_array(m.media_pk)   FROM media m   WHERE m.owner_id = u.user_id)     AS media_ids
FROM users u;

CREATE VIEW v_media AS
SELECT m.*,
    (SELECT username FROM users WHERE user_id = m.owner_id) AS owner_username,
    (SELECT json_group_array(a.user_id) FROM media_authors a WHERE a.media_pk = m.media_pk) AS author_ids,
    (SELECT json_group_array(l.user_id) FROM likes l WHERE l.media_pk = m.media_pk)         AS like_user_ids,
    (SELECT json_group_array(json_object('id', c.comment_pk, 'user_id', c.user_id, 'text', c.text,
                                         'parent', c.parent_comment_pk, 'created_at', c.created_at))
       FROM comments c WHERE c.media_pk = m.media_pk)                                       AS comments,
    (SELECT json_group_array(DISTINCT c.user_id) FROM comments c WHERE c.media_pk = m.media_pk) AS comment_user_ids,
    (SELECT json_group_array(r.user_id) FROM reposts r WHERE r.media_pk = m.media_pk)       AS repost_user_ids
FROM media m;

-- How complete the collected lists are compared to the counts Instagram reports.
CREATE VIEW v_coverage AS
SELECT 'user' AS entity_type, u.user_id AS entity_id, u.username AS label, 'followers' AS relation,
       u.follower_count AS expected,
       (SELECT COUNT(*) FROM follows f WHERE f.followee_id = u.user_id) AS collected
  FROM users u WHERE u.follower_count IS NOT NULL
UNION ALL
SELECT 'user', u.user_id, u.username, 'following', u.following_count,
       (SELECT COUNT(*) FROM follows f WHERE f.follower_id = u.user_id)
  FROM users u WHERE u.following_count IS NOT NULL
UNION ALL
SELECT 'media', m.media_pk, m.code, 'likes', m.like_count,
       (SELECT COUNT(*) FROM likes l WHERE l.media_pk = m.media_pk)
  FROM media m WHERE m.like_count IS NOT NULL
UNION ALL
SELECT 'media', m.media_pk, m.code, 'comments', m.comment_count,
       (SELECT COUNT(*) FROM comments c WHERE c.media_pk = m.media_pk)
  FROM media m WHERE m.comment_count IS NOT NULL;
