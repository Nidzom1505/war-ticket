# 🎫 TicketWar — Cloud Microservices Architecture & UAS Ready

Sistem pemesanan tiket konser terdistribusi (**TicketWar**) berbasis **5 Microservices (DDD)**, **Pure Stateless JWT**, **API Gateway + Load Balancer + Edge CDN Cache**, **Dynamic Horizontal Autoscaling**, **Dynamic Database Sharding (Auto Scale-Out & Scale-In)**, dan **Cross-Node Disaster Recovery (2 PC/Laptop)** sesuai dokumen *Rancangan Arsitektur Cloud Sistem War Tiket*.

Bisa dijalankan dengan **2 mode**:
1. **Mode Native Windows (100% Tanpa Docker)** — cukup Python + Node.js!
2. **Mode Docker Compose** — sesuai Lampiran A dokumen (`docker-compose.yml`, `docker-compose-laptop1.yml`, `docker-compose-laptop2.yml`).

---

## 🏛️ Struktur Microservices (Sesuai Dokumen Bab III–IV)

```text
war-ticket/
├── services/                         # 5 Microservices + Shared Common Package
│   ├── Dockerfile                    # Single parameterized Dockerfile (ARG SERVICE_NAME)
│   ├── requirements.txt
│   ├── common/                       # db.py, shard_manager.py, redis_client.py, auth_middleware.py, app_factory.py
│   ├── auth/app.py                   # Auth & Identity Context (Pure Stateless JWT, tabel users)
│   ├── catalog/app.py                # Event Catalog Context (concerts, ticket_categories, /internal/catalog/*)
│   ├── order/app.py                  # Order Ingestion Context (fast-ingestion, Redis queue, dynamic sharding)
│   ├── worker/app.py                 # Allocation Worker Pool (BLPOP, distributed seat lock, sharded write)
│   └── ticket/app.py                 # Ticket & Audit Context (/api/tickets/mine, /internal/tickets, audit_logs)
├── gateway/nginx.conf                # API Gateway, Load Balancer, Rate Limit, blokir /internal/* (404), Edge CDN Cache
├── autoscaler/autoscaler.py          # Autoscaler dinamis (Docker API & Native mode)
├── postgres/                         # init.sql (no cross-domain FK), citus_init.sql, postgresql.conf (WAL/PITR)
├── backup/                           # backup.sh (pg_dump + AES-256) & drp_sync.py (Cross-Node PC 1 -> PC 2)
├── native_runner/                    # Runner 100% Tanpa Docker (cluster.py + local_broker.py)
├── frontend/                         # Vue 3 SPA + Halaman Tiket Saya + Panel Kontrol UAS (/monitor)
├── load-test/                        # war-test.js (500 VU), stress-test.js (1000 VU), locustfile.py
├── tests/verify_uas.py               # Skrip verifikasi otomatis seluruh 5 kriteria UAS
├── docker-compose.yml                # Single-host microservices stack (scalable)
├── docker-compose-laptop1.yml        # Lampiran A.1.1 (Primary & Shard 1)
├── docker-compose-laptop2.yml        # Lampiran A.1.2 (Backup & Shard 2)
└── start-native.ps1                  # Launcher 1-klik tanpa Docker
```

---

## 🚀 Cara Menjalankan TANPA Docker (Windows / Linux)

### 1. Build Frontend (cukup 1x di awal)
```powershell
cd frontend
npm install
npm run build
cd ..
```

### 2. Jalankan Cluster Native
**Di PC 1 (Primary):**
```powershell
.\start-native.ps1
```
*(Atau langsung: `python native_runner/cluster.py --role primary --port 8080`)*

**Di PC 2 (Backup/Failover untuk Uji DRP UAS #5):**
```powershell
.\start-native.ps1 -Role backup
```
*(Pastikan PC 1 & PC 2 di Wi-Fi/LAN/hotspot yang sama, lalu hubungkan URL PC 2 misal `http://192.168.1.20:8080` di menu **Panel UAS → Bagian 5** pada PC 1!)*

### 3. Akses Aplikasi & Dashboard UAS
- **Aplikasi Web**: `http://localhost:8080`
- **Panel Kontrol & Demo 5 Soal UAS**: `http://localhost:8080/monitor`
- **Akun Demo**:
  - Customer: `johndoe` / `user123`
  - Event Organizer: `eo_coldplay` / `eo123`
  - Admin: `admin` / `admin123`

---

## 🧪 Panduan Demo 5 Soal UAS (via `/monitor`)

1. **Soal 1 — Manual Scale ke 2 → Login → Matikan Server #1 & #2 → Nyalakan #4 & #5 (Stateless Login)**
   - Buka `/monitor` → klik **Scale ke 2 (#1 & #2)**.
   - Login sebagai `johndoe` / `user123`.
   - Kembali ke `/monitor` → klik **Matikan #1&#2 → Nyalakan #4&#5**.
   - Klik **Cek Sesi Stateless (`/api/auth/me`)** atau buka `/tickets` / pesan tiket → respons **`200 OK`** dilayani oleh `auth-4`/`auth-5` & diproses worker `#4`/`#5` **tanpa ter-logout**.

2. **Soal 2 — Uji CDN**
   - Di `/monitor` Bagian 2, klik **Purge Cache**, lalu klik **Uji Asset Poster CDN** atau **Uji API Catalog Cache** 2 kali berturut-turut:
     - Request #1: `X-Cache-Status: MISS` (latensi origin lebih tinggi)
     - Request #2+: `X-Cache-Status: HIT` (latensi sangat rendah langsung dari Edge Cache)
   - Bisa juga dicek lewat DevTools (`Network → Response Headers`) atau `curl -I http://localhost:8080/cdn/coldplay-stage.svg`.

3. **Soal 3 — Uji Autoscaling (Auto Nambah & Auto Mengurangi)**
   - Di `/monitor` Bagian 3, klik **Suntik Beban 45 Antrean** (atau jalankan `locust -f load-test/locustfile.py --host http://localhost:8080`).
   - Amati jumlah `worker` & `order` **otomatis bertambah (Scale-Out)** saat antrean tinggi, lalu setelah antrean habis & cooldown tercapai akan **otomatis berkurang (Scale-In)** kembali ke 2.

4. **Soal 4 — Uji Dynamic Sharding (Otomatis Menambah & Mengurangi)**
   - Di `/monitor` Bagian 4:
     - Klik **Suntik 12 Order** (1–2x hingga melebihi batas 10 baris/shard) → sistem **otomatis menambah `shard_3`** (`shard_3.db`) dan memigrasikan sebagian data ke sana.
     - Klik **Hapus 10 Order** → saat rata-rata baris turun di bawah ambang batas, sistem **otomatis menguras & menghapus `shard_3`** kembali ke 2 shard tanpa kehilangan sisa data.

5. **Soal 5 — Uji Disaster Recovery (Entri PC 1 → Tunggu 1 Menit → Matikan PC 1 → Cek PC 2)**
   - Jalankan PC 1 (`--role primary`) dan PC 2 (`--role backup`) di jaringan yang sama.
   - Di PC 1 `/monitor` Bagian 5, masukkan URL PC 2 (contoh `http://192.168.1.20:8080`) dan aktifkan **Auto-Sync tiap 5 dtk**.
   - Entri data di PC 1 (daftar user baru / beli tiket / buat konser).
   - Tunggu 1 menit (terlihat checksum & sync count meningkat), lalu **matikan PC 1** (`Ctrl+C` atau matikan laptop).
   - Buka `http://<IP-PC-2>:8080` → cek data user baru, pesanan, dan e-ticket **100% lengkap** di PC 2!

---

## ✅ Verifikasi Otomatis

Jalankan seluruh pengujian 5 soal UAS secara otomatis tanpa Docker:
```powershell
python tests/verify_uas.py
```

---

## 🐳 Menjalankan dengan Docker Compose (Jika Docker Tersedia)

```powershell
# Single-Host Full Microservices Stack
docker compose up -d --build

# Manual Scale (Contoh Soal UAS #1)
docker compose up -d --scale worker=2 --scale order-service=2 --no-recreate

# 2 Laptop (Sesuai Lampiran A.1.1 & A.1.2)
docker compose -f docker-compose-laptop1.yml up -d --build   # Laptop 1
docker compose -f docker-compose-laptop2.yml up -d --build   # Laptop 2
```
