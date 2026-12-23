-- ==========================================
-- FILE: indexes.sql
-- CHỨC NĂNG: Tối ưu hóa truy vấn cho 100k bản ghi
-- ==========================================

-- (Bảng mock_identities không cần viết lệnh tạo Index nữa vì cột id_number_hash đã được gán UNIQUE trong schema, PostgreSQL sẽ tự động sinh index ngầm định cho nó).

-- 1. Index cho bảng tickets
-- Mục đích: Tăng tốc tìm kiếm vé máy bay khi quét QR vé hoặc tra cứu theo mã băm CCCD
CREATE INDEX IF NOT EXISTS idx_ticket_id_hash ON tickets(id_number_hash);
CREATE INDEX IF NOT EXISTS idx_ticket_flight ON tickets(flight_id);

-- 2. Index cho bảng flights
-- Mục đích: Tăng tốc khi lọc chuyến bay theo ngày giờ hoặc trạng thái
CREATE INDEX IF NOT EXISTS idx_flight_departure ON flights(departure_time);
CREATE INDEX IF NOT EXISTS idx_flight_status ON flights(status);

-- 3. Index cho bảng verification_sessions
-- Mục đích: Tăng tốc truy xuất lịch sử check-in của một người hoặc xem theo kết quả
CREATE INDEX IF NOT EXISTS idx_session_ticket ON verification_sessions(ticket_id);
CREATE INDEX IF NOT EXISTS idx_session_result ON verification_sessions(verification_result);
CREATE INDEX IF NOT EXISTS idx_session_time ON verification_sessions(created_at);