DROP TABLE IF EXISTS verification_sessions CASCADE;
DROP TABLE IF EXISTS tickets CASCADE;
DROP TABLE IF EXISTS mock_identities CASCADE;
DROP TABLE IF EXISTS flights CASCADE;

CREATE TABLE flights (
    flight_id VARCHAR(10) PRIMARY KEY,
    route VARCHAR(15) NOT NULL,
    departure_time TIMESTAMP NOT NULL,
    gate VARCHAR(10) NOT NULL,
    status VARCHAR(20) DEFAULT 'ON_TIME' CHECK (status IN ('ON_TIME', 'DELAYED', 'BOARDING', 'CANCELLED'))
);

CREATE TABLE mock_identities (
    mock_identity_id VARCHAR(20) PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    dob DATE NOT NULL,
    sex CHAR(1) CHECK (sex IN ('M', 'F')),
    id_number_hash CHAR(64) NOT NULL UNIQUE,
    face_ref VARCHAR(255) NOT NULL
);

CREATE TABLE tickets (
    ticket_id VARCHAR(20) PRIMARY KEY,
    passenger_name VARCHAR(100) NOT NULL,
    id_number_hash CHAR(64) NOT NULL,
    flight_id VARCHAR(10) NOT NULL REFERENCES flights(flight_id) ON DELETE CASCADE,
    seat VARCHAR(5) NOT NULL,
    booking_status VARCHAR(20) NOT NULL DEFAULT 'CONFIRMED' CHECK (booking_status IN ('CONFIRMED', 'CANCELLED'))
);

CREATE TABLE verification_sessions (
    session_id VARCHAR(32) PRIMARY KEY,
    ticket_id VARCHAR(20) REFERENCES tickets(ticket_id),
    id_number_masked VARCHAR(20),
    verification_result VARCHAR(20) NOT NULL CHECK (verification_result IN ('PASS', 'FAIL')),
    fail_reason VARCHAR(50),
    qr_ticket_ms NUMERIC(8,1),
    db_lookup_ms NUMERIC(8,1),
    qr_identity_ms NUMERIC(8,1),
    text_match_ms NUMERIC(8,1),
    liveness_ms NUMERIC(8,1),
    face_verify_ms NUMERIC(8,1),
    total_ms NUMERIC(8,1),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);