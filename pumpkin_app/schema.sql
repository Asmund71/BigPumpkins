CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS imported_rows (
    source_key text PRIMARY KEY,
    payload jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS growers (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    surname text,
    country text
);

CREATE TABLE IF NOT EXISTS pumpkins (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    year smallint NOT NULL CHECK (year BETWEEN 1900 AND 2199),
    weight_lbs numeric NOT NULL CHECK (weight_lbs > 0),
    weight_kg numeric NOT NULL CHECK (weight_kg > 0),
    grower_id uuid REFERENCES growers(id),
    ott numeric,
    pct_chart numeric,
    color text,
    sources jsonb NOT NULL,
    search_text text NOT NULL
);

CREATE TABLE IF NOT EXISTS source_alias (
    source_key text PRIMARY KEY REFERENCES imported_rows(source_key),
    pumpkin_id uuid NOT NULL REFERENCES pumpkins(id)
);

CREATE TABLE IF NOT EXISTS pedigree (
    child_id uuid PRIMARY KEY REFERENCES pumpkins(id) ON DELETE CASCADE,
    mother_id uuid REFERENCES pumpkins(id),
    father_id uuid REFERENCES pumpkins(id),
    mother_label text,
    father_label text
);

CREATE INDEX IF NOT EXISTS pumpkin_search_idx ON pumpkins USING gin (search_text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS pumpkin_kg_idx ON pumpkins (weight_kg);
CREATE INDEX IF NOT EXISTS pumpkin_lbs_idx ON pumpkins (weight_lbs);
CREATE INDEX IF NOT EXISTS pumpkin_year_idx ON pumpkins (year);
CREATE INDEX IF NOT EXISTS pumpkin_grower_year_idx ON pumpkins (grower_id, year);
CREATE INDEX IF NOT EXISTS pedigree_mother_idx ON pedigree (mother_id, father_id);
CREATE INDEX IF NOT EXISTS pedigree_father_idx ON pedigree (father_id, mother_id);

CREATE OR REPLACE VIEW progeny AS
SELECT mother_id AS seed_id, child_id FROM pedigree WHERE mother_id IS NOT NULL
UNION ALL
SELECT father_id, child_id FROM pedigree WHERE father_id IS NOT NULL
    AND father_id IS DISTINCT FROM mother_id;
