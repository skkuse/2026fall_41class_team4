PRAGMA foreign_keys = ON;
PRAGMA user_version = 4;

CREATE TABLE dataset (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE source_files (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64)
);
CREATE TABLE nodes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    node_type TEXT NOT NULL,
    latitude REAL NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude REAL NOT NULL CHECK (longitude BETWEEN -180 AND 180)
);
CREATE TABLE edges (
    id INTEGER PRIMARY KEY,
    start_node INTEGER NOT NULL REFERENCES nodes(id),
    end_node INTEGER NOT NULL REFERENCES nodes(id),
    distance REAL NOT NULL CHECK (distance > 0),
    route_type TEXT NOT NULL CHECK (route_type IN ('일반길', '샛길')),
    CHECK (start_node != end_node)
);
CREATE TABLE buildings (
    id INTEGER PRIMARY KEY,
    building_no TEXT UNIQUE,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    address TEXT,
    node_id INTEGER REFERENCES nodes(id),
    description TEXT,
    latitude REAL CHECK (latitude BETWEEN -90 AND 90),
    longitude REAL CHECK (longitude BETWEEN -180 AND 180),
    source_url TEXT,
    category TEXT NOT NULL DEFAULT '교내 건물',
    CHECK ((latitude IS NULL) = (longitude IS NULL))
);
CREATE TABLE building_floors (
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    floor TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (building_id, floor)
);
CREATE TABLE building_entrances (
    id INTEGER PRIMARY KEY,
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    node_id INTEGER NOT NULL REFERENCES nodes(id),
    floor TEXT,
    name TEXT NOT NULL,
    access_status TEXT NOT NULL CHECK (access_status IN ('public', 'scheduled', 'candidate', 'closed')),
    schedule_key TEXT REFERENCES dataset(key),
    evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0),
    UNIQUE (building_id, node_id),
    CHECK ((access_status = 'scheduled' AND schedule_key IS NOT NULL) OR access_status != 'scheduled')
);
CREATE INDEX entrance_node ON building_entrances(node_id);

CREATE TABLE indoor_points (
    node_id INTEGER NOT NULL REFERENCES nodes(id),
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    floor TEXT NOT NULL CHECK (length(trim(floor)) > 0),
    PRIMARY KEY (node_id, building_id, floor)
);
CREATE TABLE facilities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    category TEXT NOT NULL,
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    floor TEXT,
    room TEXT,
    description TEXT,
    node_id INTEGER REFERENCES nodes(id),
    source_path TEXT NOT NULL REFERENCES source_files(path),
    source_sheet TEXT,
    source_row INTEGER,
    source_url TEXT,
    UNIQUE(source_path, source_sheet, source_row)
);
CREATE TABLE facility_services (
    id INTEGER PRIMARY KEY,
    facility_id INTEGER NOT NULL REFERENCES facilities(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL CHECK (length(trim(keyword)) > 0),
    UNIQUE(facility_id, keyword)
);
CREATE TABLE aliases (
    id INTEGER PRIMARY KEY,
    building_id INTEGER NOT NULL REFERENCES buildings(id) ON DELETE CASCADE,
    alias TEXT NOT NULL CHECK (length(trim(alias)) > 0),
    UNIQUE (building_id, alias)
);
CREATE TABLE restaurants (
    id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    category TEXT NOT NULL,
    address TEXT NOT NULL,
    phone TEXT,
    operating_hours TEXT,
    is_on_campus INTEGER NOT NULL CHECK (is_on_campus IN (0, 1)),
    description TEXT,
    last_verified_at TEXT NOT NULL CHECK (date(last_verified_at) IS last_verified_at),
    source_row INTEGER NOT NULL UNIQUE
);
CREATE TABLE restaurant_sources (
    restaurant_id INTEGER PRIMARY KEY REFERENCES restaurants(id) ON DELETE CASCADE,
    source_url TEXT,
    source_type TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    verified_at TEXT,
    verification_status TEXT NOT NULL,
    notes TEXT,
    source_status INTEGER NOT NULL CHECK (source_status IN (0, 1)),
    source_row INTEGER NOT NULL UNIQUE
);
CREATE TABLE restaurant_map_links (
    id INTEGER PRIMARY KEY,
    restaurant_id INTEGER NOT NULL UNIQUE REFERENCES restaurants(id) ON DELETE CASCADE,
    naver_url TEXT NOT NULL CHECK (length(naver_url) BETWEEN 1 AND 512)
);
CREATE TABLE restaurant_locations (
    restaurant_id INTEGER PRIMARY KEY REFERENCES restaurants(id) ON DELETE CASCADE,
    latitude REAL NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude REAL NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    match_method TEXT NOT NULL,
    source_url TEXT,
    observed_at TEXT
);
CREATE TABLE menu_items (
    id INTEGER PRIMARY KEY,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    price INTEGER,
    price_status TEXT NOT NULL CHECK (price_status IN ('fixed', 'market', 'unlisted')),
    source_id TEXT NOT NULL UNIQUE,
    source_row INTEGER NOT NULL UNIQUE,
    CHECK (
        (price_status = 'fixed' AND typeof(price) = 'integer' AND price >= 0)
        OR (price_status IN ('market', 'unlisted') AND price IS NULL)
    )
);

CREATE TABLE indoor_passages (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    start_node INTEGER NOT NULL REFERENCES nodes(id),
    end_node INTEGER NOT NULL REFERENCES nodes(id),
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    end_building_id INTEGER NOT NULL REFERENCES buildings(id),
    start_floor TEXT NOT NULL,
    end_floor TEXT NOT NULL,
    passage_type TEXT NOT NULL CHECK (passage_type IN ('corridor', 'stairs', 'elevator', 'bridge')),
    distance REAL NOT NULL CHECK (distance > 0),
    access_status TEXT NOT NULL CHECK (access_status IN ('draft', 'open', 'closed')),
    evidence TEXT,
    verified_on TEXT,
    schedule_key TEXT REFERENCES dataset(key),
    FOREIGN KEY (start_node, building_id, start_floor) REFERENCES indoor_points(node_id, building_id, floor),
    FOREIGN KEY (end_node, end_building_id, end_floor) REFERENCES indoor_points(node_id, building_id, floor),
    CHECK (start_node != end_node),
    CHECK (passage_type != 'corridor' OR start_floor = end_floor),
    CHECK (passage_type != 'bridge' OR building_id != end_building_id),
    CHECK (passage_type NOT IN ('stairs','elevator') OR (building_id = end_building_id AND start_floor != end_floor)),
    CHECK (access_status != 'open' OR (evidence IS NOT NULL AND verified_on IS NOT NULL))
);
CREATE TABLE floor_plan_assets (
    path TEXT PRIMARY KEY REFERENCES source_files(path),
    source_group TEXT NOT NULL,
    building_id INTEGER,
    floor TEXT,
    CHECK (floor IS NULL OR building_id IS NOT NULL),
    FOREIGN KEY (building_id) REFERENCES buildings(id),
    FOREIGN KEY (building_id, floor) REFERENCES building_floors(building_id, floor)
);
CREATE TABLE floor_plan_building_candidates (
    path TEXT NOT NULL REFERENCES floor_plan_assets(path) ON DELETE CASCADE,
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    PRIMARY KEY (path, building_id)
);
CREATE TABLE floor_asset_reviews (
    path TEXT PRIMARY KEY REFERENCES floor_plan_assets(path) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('plan', 'site_photo', 'sign')),
    decision TEXT NOT NULL CHECK (decision IN ('confirmed', 'hold', 'excluded')),
    note TEXT NOT NULL,
    submission_path TEXT NOT NULL REFERENCES source_files(path)
);
CREATE TABLE floor_asset_review_locations (
    path TEXT NOT NULL REFERENCES floor_asset_reviews(path) ON DELETE CASCADE,
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    floor TEXT,
    FOREIGN KEY (building_id, floor) REFERENCES building_floors(building_id, floor)
);
CREATE UNIQUE INDEX reviewed_photo_location
ON floor_asset_review_locations(path, building_id, coalesce(floor, ''));
CREATE VIEW published_floor_plans AS
SELECT a.path, a.building_id, a.floor
FROM floor_asset_review_locations a JOIN floor_asset_reviews r ON r.path=a.path
WHERE r.kind='plan' AND r.decision='confirmed' AND a.floor IS NOT NULL;

CREATE INDEX facilities_location ON facilities(building_id, floor, room);
CREATE INDEX facilities_name ON facilities(name);
CREATE INDEX facility_service_keyword ON facility_services(keyword);
CREATE INDEX restaurant_name ON restaurants(name);
CREATE INDEX menu_by_restaurant_and_price ON menu_items(restaurant_id, price);
CREATE INDEX edges_start ON edges(start_node);
CREATE INDEX edges_end ON edges(end_node);
CREATE INDEX indoor_passage_building ON indoor_passages(building_id, access_status);
CREATE TABLE admin_change_log (
    id INTEGER PRIMARY KEY, performed_at TEXT NOT NULL, actor TEXT NOT NULL,
    table_name TEXT, action TEXT, target_id INTEGER,
    outcome TEXT NOT NULL CHECK(outcome IN ('saved','rejected')), error_type TEXT
);
