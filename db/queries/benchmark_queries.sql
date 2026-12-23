-- ==========================================
-- FILE: benchmark_queries.sql
-- CHỨC NĂNG: Các truy vấn mẫu cho luồng xác thực (chạy bằng EXPLAIN ANALYZE)
-- Chạy: docker exec -i egate-pg psql -U kiosk -d kiosk < db/queries/benchmark_queries.sql
-- ==========================================

-- 1. Tra định danh giả theo hash số định danh (hash lấy từ chính bảng, không hard-code).
EXPLAIN ANALYZE
SELECT mock_identity_id, name, dob, sex, face_ref
FROM mock_identities
WHERE id_number_hash = (
    SELECT id_number_hash FROM mock_identities WHERE mock_identity_id = 'MID000004'
);

-- 2. Tra vé và JOIN chuyến bay (đúng truy vấn backend dùng cho db_lookup_ms).
EXPLAIN ANALYZE
SELECT t.ticket_id, t.passenger_name, t.id_number_hash, t.booking_status,
       f.departure_time, f.status
FROM tickets t
JOIN flights f ON f.flight_id = t.flight_id
WHERE t.ticket_id = 'TK000004';

-- 3. Kiểm tra chéo: vé hợp lệ của một người (so qua hash, schema không còn số thô).
EXPLAIN ANALYZE
SELECT t.ticket_id, t.booking_status, f.status AS flight_status
FROM tickets t
JOIN mock_identities m ON t.id_number_hash = m.id_number_hash
JOIN flights f ON t.flight_id = f.flight_id
WHERE m.mock_identity_id = 'MID000004'
  AND t.booking_status = 'CONFIRMED';

-- 4. Thống kê số vé theo trạng thái.
EXPLAIN ANALYZE
SELECT booking_status, COUNT(*)
FROM tickets
GROUP BY booking_status;