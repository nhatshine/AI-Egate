-- Tạo DB riêng cho pytest (fixture chạy lại db/schema.sql có DROP TABLE nên không dùng DB kiosk).
CREATE DATABASE kiosk_test OWNER kiosk;