-- ============================================================================
-- TicketWar – Citus Horizontal Sharding Setup (Sesuai Dokumen Bab 2.2)
-- Jalankan pada pg-coordinator setelah node shard terdaftar.
-- ============================================================================
CREATE EXTENSION IF NOT EXISTS citus;

-- Tabel referensi direplikasi otomatis ke semua shard (users & concerts)
SELECT create_reference_table('users');
SELECT create_reference_table('concerts');

-- Tabel transaksional dipartisi berdasarkan concert_id
-- (Shard 1: hash ganjil / Laptop 1, Shard 2: hash genap / Laptop 2)
-- Catatan: jalankan pada skema Citus tanpa unique constraint lintas shard
-- SELECT create_distributed_table('ticket_categories', 'concert_id');
-- SELECT create_distributed_table('orders', 'concert_id');
-- SELECT create_distributed_table('tickets', 'concert_id');
