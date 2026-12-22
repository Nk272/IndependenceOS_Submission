-- ABOUTME: Keeps a revisioned projection and immutable transition history per encounter.
-- ABOUTME: Uses unique delivery and posting keys for replay across transaction boundaries.
CREATE TABLE IF NOT EXISTS visit(
    id TEXT PRIMARY KEY, patient TEXT NOT NULL, source TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(
    visitId TEXT REFERENCES visit(id), version INTEGER, event TEXT NOT NULL, actor TEXT NOT NULL,
    snapshot TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(visitId, version));
CREATE TABLE IF NOT EXISTS inbox(
    id TEXT PRIMARY KEY, stream TEXT, seq INTEGER CHECK(seq>0), payload TEXT, applied INTEGER,
    UNIQUE(stream,seq));
CREATE TABLE IF NOT EXISTS quarantine(id TEXT, digest TEXT);
CREATE TABLE IF NOT EXISTS outbox(
    visitId TEXT PRIMARY KEY REFERENCES visit(id), requestKey TEXT UNIQUE, packet TEXT,
    status TEXT, lease INTEGER);
CREATE TABLE IF NOT EXISTS journal(
    reference TEXT, kind TEXT, cents INTEGER NOT NULL, PRIMARY KEY(reference,kind));
