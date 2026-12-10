# 🎬 Panduan Lengkap Video Presentasi & Praktek UAS — TicketWar Cloud Architecture

Dokumen ini adalah **skenario lengkap detik-per-detik, naskah penjelasan (talking points), perintah terminal persis, bukti visual yang wajib direkam, serta langkah troubleshooting** untuk video presentasi & demo praktek UAS mata kuliah **Komputasi Awan** (Kelompok 1 — Sistem War Tiket).

---

## 📌 Bagian 0 — Persiapan SEBELUM Rekam Video (Wajib Dilakukan H-1!)

### A. Cara Push dari Laptop Ini & Build di Komputer Docker
> **Penting:** `git push` ke GitHub **hanya mengirim kode sumber**, **bukan** otomatis mem-build Docker. Build Docker terjadi saat kamu menjalankan `docker compose up -d --build` di komputer yang punya Docker Desktop.

**1. Di laptopmu sekarang (push ke GitHub):**
```powershell
cd d:\Project\war-ticket
git status
git add .
git commit -m "Implementasi 5 microservices, CDN, autoscaling, dynamic sharding, dan DRP sesuai dokumen UAS"
git push origin main
```

**2. Di PC 1 & PC 2 (yang sudah ada Docker Desktop, pastikan Docker Desktop statusnya `Engine running`):**
```powershell
git clone <URL_REPO_GITHUB_KAMU> war-ticket
cd war-ticket
copy .env.example .env
```
*(Jika folder sudah pernah di-clone sebelumnya, cukup jalankan `git pull origin main` lalu pastikan file `.env` ada).*

**3. Cek `.env` pada PC 1 dan PC 2:**
Buka `.env` di kedua PC dan pastikan nilai ini **100% SAMA** di PC 1 maupun PC 2:
```env
JWT_SECRET_KEY=ticketwar-super-secret-stateless-jwt-key-2026
DRP_SYNC_SECRET=ticketwar-drp-sync-2026
```

**4. Build & Jalankan di PC 1 dan PC 2 (lakukan SEBELUM mulai rekam agar tidak menunggu download image saat rekaman!):**
```powershell
docker compose up -d --build
```
Tunggu hingga build selesai (pertama kali ±2–4 menit, setelahnya instan < 10 detik karena sudah ter-cache).

**5. Verifikasi semua kontainer hidup:**
```powershell
docker compose ps
```
Pastikan status semua layanan `Up` / `healthy`:
- `ticketwar-nginx-gateway-1` (port `8080->80`)
- `ticketwar-auth-service-1`, `ticketwar-auth-service-2`
- `ticketwar-catalog-service-1`, `ticketwar-catalog-service-2`
- `ticketwar-order-service-1`, `ticketwar-order-service-2`
- `ticketwar-ticket-service-1`, `ticketwar-ticket-service-2`
- `ticketwar-worker-1`, `ticketwar-worker-2`
- `ticketwar-redis-master-1` (`healthy`)
- `ticketwar-pg-coordinator-1` (`healthy`)
- `ticketwar-autoscaler-1`

**6. Cek IP LAN PC 1 dan PC 2 (untuk Soal #5 DRP):**
Hubungkan PC 1 dan PC 2 ke **Wi-Fi / Hotspot HP yang sama**, lalu jalankan di masing-masing PC:
```powershell
ipconfig
```
Catat `IPv4 Address` keduanya, misalnya:
- **PC 1 (Primary)**: `192.168.1.10`
- **PC 2 (Backup)**: `192.168.1.20`

Tes koneksi dari PC 1 ke PC 2 (pastikan Windows Firewall tidak memblokir port `8080`):
```powershell
curl.exe http://192.168.1.20:8080/api/health
```
> **Jika diblokir Firewall Windows di PC 2**, buka PowerShell (Run as Administrator) di PC 2 lalu jalankan:
> ```powershell
> New-NetFirewallRule -DisplayName "TicketWar Port 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
> ```

### B. Setup Layar Rekaman (OBS / Screen Recorder)
Biar videonya profesional, jelas dibaca dosen, dan tidak bolak-balik bingung:
1. **Browser (Chrome/Edge)** di sebelah kiri — buka `http://localhost:8080` + buka **DevTools (`F12`) → Tab `Network`** (centang **Disable cache** HANYA untuk memastikan cache browser mati saat uji CDN sehingga yang terlihat murni cache dari Nginx CDN!).
2. **PowerShell / Windows Terminal** (dibagi 2 tab atau 2 pane, font ukuran minimal 14pt) di sebelah kanan.
3. Siapkan **rekaman HP/kamera tambahan** (atau screen recording PC 2) khusus untuk **Soal #5** agar dosen melihat jelas PC 1 benar-benar dimatikan lalu PC 2 dibuka.

---

## 🎙️ Rundown Video Presentasi (±12–15 Menit)

| Segmen | Durasi | Pembicara (Rekomendasi Sesuai Pembagian Laporan) |
|---|---|---|
| **Opening & Arsitektur Cloud** | 2 menit | Anggota 1 (Muhammad Nidzom Imtiyaz) |
| **Praktek Soal 1: Manual Scale & Stateless Login** | 2,5 menit | Anggota 2 (Fahmudianto Saputro) |
| **Praktek Soal 2: Uji CDN** | 2 menit | Anggota 2 / Anggota 1 |
| **Praktek Soal 3: Uji Autoscaling (Scale-Out & Scale-In)** | 3 menit | Anggota 4 & 5 (Abduljabar & Faysal) |
| **Praktek Soal 4: Uji Dynamic Sharding (Auto Tambah & Kurang)** | 2,5 menit | Anggota 3 (Muhammad Abdullah Azzam) |
| **Praktek Soal 5: Uji Disaster Recovery (PC 1 → 1 Menit → Matikan PC 1 → PC 2)** | 3 menit | Anggota 3 + Seluruh Tim |
| **Closing & Kesimpulan** | 30 detik | Anggota 1 |

---

## 🎬 SKENARIO DETAIL PER SEGMEN

---

### SEGMEN 1 — Opening & Penjelasan Arsitektur (2 Menit)

**Tampilkan di layar:**
- Halaman cover laporan & Gambar Topologi Cloud (Bab 2.1 & Bab 3.1).
- Terminal menjalankan `docker compose ps` untuk membuktikan 5 microservices sudah berjalan.

**Naskah / Talking Points:**
> *"Assalamu'alaikum warahmatullahi wabarakatuh. Kami dari Kelompok 1 akan mempresentasikan sekaligus mendemonstrasikan hasil implementasi Arsitektur Cloud pada sistem **TicketWar**."*
>
> *"Sistem kami telah dimigrasi dari arsitektur monolitik menjadi **5 microservices terpisah** berdasarkan Domain-Driven Design: **Auth Service** (Pure Stateless JWT), **Catalog Service**, **Order Ingestion Service**, **Allocation Worker Pool**, dan **Ticket & Audit Service**, yang semuanya berada di belakang **Nginx API Gateway & Load Balancer** sebagai satu-satunya pintu masuk pada port 8080, dilengkapi **Redis 7** untuk antrean FIFO & distributed seat lock, **PostgreSQL 16** dengan dynamic sharding & WAL archiving, serta **Autoscaler**."*

**Bonus pembuktian keamanan Gateway (10 detik, nilai plus tinggi!):**
```powershell
curl.exe -i http://localhost:8080/internal/catalog/categories/1
```
Tunjukkan respons **`HTTP/1.1 404 Not Found`** → jelaskan: *"Sesuai rancangan Bab 4.2, seluruh endpoint `/internal/*` diblokir di API Gateway agar tidak bisa diakses publik."*

---

### SEGMEN 2 — PRAKTEK SOAL 1: Manual Scale ke 2, Login, Matikan 2 Server, Nyalakan #4 & #5 (Stateless Login)

**Kriteria UAS:**
> *Lakukan manual scale ke 2, login ke aplikasi, matikan 2 server ini, nyalakan worker ke 4 dan 5 dan tidak boleh logout (stateless login).*

#### Langkah Praktek (Rekam Layar Penuh):

**Langkah 1.1 — Pastikan Manual Scale ke 2 Replika:**
```powershell
docker compose up -d --scale auth-service=2 --scale order-service=2 --scale worker=2 --no-recreate
docker compose ps
```
Tunjukkan ke kamera: hanya ada kontainer `-1` dan `-2` yang aktif untuk `auth-service`, `order-service`, dan `worker`.

**Langkah 1.2 — Login ke Aplikasi di Browser:**
1. Di browser buka `http://localhost:8080/login`.
2. Login dengan akun **`johndoe`** / password **`user123`**.
3. Di DevTools (`F12` → `Network`), klik request `POST /api/auth/login` → buka **Response Headers** → tunjukkan:
   - `X-Server-ID: <id-kontainer-1-atau-2>`
   - Di kanan atas NavBar juga muncul badge server aktif & status user `johndoe (customer)`.
4. Buka DevTools → tab `Application` → `Local Storage` → tunjukkan token **JWT** tersimpan di sisi client (tidak ada sesi di memori server/Redis).

**Langkah 1.3 — Matikan Server #1 & #2, Nyalakan Server & Worker #4 & #5:**
> **Catatan Penting Docker:** Agar Docker membuat kontainer bernomor `-4` dan `-5`, kita naikkan scale ke `5`, lalu langsung matikan `-1`, `-2`, dan `-3` sehingga **hanya `-4` dan `-5` yang menyala**!
```powershell
# Buat kontainer sampai nomor 5 (termasuk #4 dan #5)
docker compose up -d --scale auth-service=5 --scale order-service=5 --scale worker=5 --no-recreate

# Matikan server & worker #1, #2 (dan #3) sehingga HANYA #4 dan #5 yang hidup!
docker stop ticketwar-auth-service-1 ticketwar-auth-service-2 ticketwar-auth-service-3
docker stop ticketwar-order-service-1 ticketwar-order-service-2 ticketwar-order-service-3
docker stop ticketwar-worker-1 ticketwar-worker-2 ticketwar-worker-3

# Tunjukkan status kontainer!
docker compose ps
```
Sorot output `docker compose ps` di video:
- `-1`, `-2`, `-3` berstatus **`Exited`** (MATI).
- Hanya **`-4` dan `-5`** yang berstatus **`Up (healthy)`**!

*(Tunggu 5 detik agar DNS internal Nginx `resolver 127.0.0.11 valid=5s` otomatis menyegarkan daftar kontainer aktif).*

**Langkah 1.4 — Buktikan TIDAK LOGOUT & Transaksi Tetap Jalan di #4 & #5:**
1. Kembali ke browser, **tekan F5 (Refresh)** halaman web → user **`johndoe` tetap login (TIDAK ter-logout!)**.
2. Klik menu **"Tiket Saya"** (`/tickets`) dan/atau lakukan **pesan 1 tiket** di War Room (`Coldplay` → `CAT 1` → `AMBIL TIKET SEKARANG`).
3. Di DevTools (`Network`), klik request `GET /api/tickets/mine` atau `POST /api/orders/reserve` → tunjukkan:
   - Status **`200 OK` / `202 Accepted`**.
   - Header **`X-Server-ID`** sekarang sudah berubah menjadi ID kontainer **#4 atau #5**!
4. Di terminal, jalankan `docker logs --tail 5 ticketwar-worker-4` atau `ticketwar-worker-5` untuk membuktikan **worker ke-4 / ke-5** benar-benar memproses pesanan tersebut hingga E-Ticket terbit!

**Naskah Penjelasan Soal 1:**
> *"Terlihat saat server 1 dan 2 dimatikan total dan digantikan sepenuhnya oleh server serta worker nomor 4 dan 5, pengguna `johndoe` sama sekali tidak mengalami logout. Hal ini terjadi karena kami menerapkan **Pure Stateless JWT Authentication**: tidak ada data sesi yang disimpan di RAM server maupun Redis, dan setiap replika memverifikasi tanda tangan kriptografis token secara independen."*

*(Setelah selesai Soal 1, rapikan kembali ke 2 replika sebelum masuk Soal 2:)*
```powershell
docker compose up -d --scale auth-service=2 --scale order-service=2 --scale worker=2 --remove-orphans
```

---

### SEGMEN 3 — PRAKTEK SOAL 2: Uji CDN (Edge Cache HIT / MISS & Latensi)

**Kriteria UAS:**
> *Uji CDN.*

#### Langkah Praktek (Rekam Terminal + DevTools):

**Langkah 2.1 — Uji Cache API Katalog di Edge Nginx CDN:**
Jalankan perintah `curl.exe` **2 kali berturut-turut** (dalam rentang < 15 detik):
```powershell
# Request ke-1 (belum ada di Edge Cache -> MISS)
curl.exe -s -o NUL -w "Status:%{http_code} | Total:%{time_total}s\n" -D - http://localhost:8080/api/catalog/concerts

# Request ke-2 (langsung diambil dari Edge CDN Cache -> HIT!)
curl.exe -s -o NUL -w "Status:%{http_code} | Total:%{time_total}s\n" -D - http://localhost:8080/api/catalog/concerts
```
Sorot 3 header bukti di layar:
1. Request ke-1:
   - `X-Cache-Status: MISS`
   - `X-CDN-Edge: TicketWar-Nginx-CDN`
   - Waktu respons lebih lama (karena hit ke origin `catalog-service` + PostgreSQL + Redis).
2. Request ke-2:
   - `X-Cache-Status: HIT`
   - `X-CDN-Edge: TicketWar-Nginx-CDN`
   - Waktu respons jauh lebih cepat (**drop drastis** karena langsung disajikan dari cache memori Edge tanpa menyentuh backend Python maupun PostgreSQL!).

**Langkah 2.2 — Uji Cache Static Assets Frontend di Browser DevTools:**
1. Buka tab `Network` di browser (pastikan *Disable cache* browser dicentang agar cache browser tidak menipu).
2. Refresh halaman `http://localhost:8080`.
3. Klik salah satu file di `/assets/index-*.js` atau `.css` → buka **Response Headers** → tunjukkan:
   - `Cache-Control: public, max-age=604800, immutable`
   - `X-Cache-Status: HIT`
   - `X-CDN-Edge: TicketWar-Nginx-CDN`

**Langkah 2.3 (Nilai Plus — Uji Ketahanan Cache Saat Origin Mati):**
```powershell
# Hentikan sementara catalog-service
docker compose stop catalog-service

# Akses lagi /api/catalog/concerts -> TETAP 200 OK (X-Cache-Status: HIT / STALE) dari Edge CDN!
curl.exe -I http://localhost:8080/api/catalog/concerts

# Nyalakan kembali catalog-service
docker compose start catalog-service
```

**Naskah Penjelasan Soal 2:**
> *"Pada pengujian CDN, permintaan pertama menghasilkan `X-Cache-Status: MISS` karena Edge Proxy harus mengambil data dari origin. Pada permintaan berikutnya status berubah menjadi `X-Cache-Status: HIT` dengan penurunan waktu respons signifikan dan header `Cache-Control` aktif. Bahkan berkat `proxy_cache_use_stale`, katalog tetap bisa melayani pembacaan saat origin mengalami gangguan sesaat."*

---

### SEGMEN 4 — PRAKTEK SOAL 3: Uji Autoscaling (Auto Nambah & Auto Mengurangi)

**Kriteria UAS:**
> *Uji autoscaling (auto nambah dan mengurangi).*

#### Persiapan Sebelum Tembak Beban:
Pastikan kuota tiket cukup besar agar ratusan pesanan masuk ke antrean `order_queue` dan memicu autoscaler!
```powershell
# Pastikan awal 2 worker & 2 order-service
docker compose up -d --scale worker=2 --scale order-service=2 --no-recreate

# Perbesar kuota tiket di PostgreSQL & Redis (misal jadi 5000 tiket agar antrean panjang!)
docker exec ticketwar-pg-coordinator-1 psql -U ticketwar -d ticketwar_db -c "UPDATE ticket_categories SET total_quota=5000, available_quota=5000;"
docker exec ticketwar-redis-master-1 redis-cli SET quota:1 5000
docker exec ticketwar-redis-master-1 redis-cli SET quota:3 5000
```

#### Langkah Praktek (Buka 2 Terminal Berdampingan!):

**Terminal Kiri — Pantau Log Autoscaler secara Live:**
```powershell
docker compose logs -f autoscaler
```

**Terminal Kanan — Pantau Jumlah Kontainer Worker & Tembak Beban dengan k6:**
1. Tunjukkan kondisi awal dulu:
   ```powershell
   docker compose ps worker order-service
   ```
   *(Terlihat: 2 worker, 2 order-service).*
2. Jalankan **Grafana k6 Load Test** (tidak perlu install k6 di Windows, langsung pakai image Docker `grafana/k6`):
   ```powershell
   docker run --rm -v "${PWD}/load-test:/scripts" --network=ticketwar_net -e TARGET_URL=http://nginx-gateway/api grafana/k6 run --vus 150 --duration 40s /scripts/war-test.js
   ```
   *(Jika butuh pemicu antrean instan yang sangat jelas terlihat di kamera, bisa juga langsung menyuntik 60 job ke Redis `order_queue` di tengah-tengah tes).*
3. **Amati Terminal Kiri (`autoscaler`)**:
   - Akan muncul log **`HIGH LOAD / MEDIUM LOAD -> SCALE-OUT workers 2->4->...`**!
   - Jalankan `docker compose ps worker order-service` di terminal lain → tunjukkan jumlah kontainer **otomatis bertambah** tanpa perintah manual!
4. **Tunggu k6 selesai (beban turun ke 0 & antrean habis)**:
   - Jangan di-cut dulu — biarkan ~25–30 detik (4x interval pengecekan idle).
   - Amati Terminal Kiri (`autoscaler`): akan muncul log **`LOW LOAD cooldown reached -> SCALE-IN workers ... -> 2`**!
   - Jalankan lagi `docker compose ps worker order-service` → tunjukkan jumlah kontainer **otomatis berkurang kembali ke baseline (2)**!

**Naskah Penjelasan Soal 3:**
> *"Kontainer autoscaler kami memantau panjang antrean Redis (`LLEN order_queue`) dan utilisasi CPU setiap 5 detik. Saat kami menembakkan beban uji dengan Grafana k6, antrean melonjak melewati ambang batas sehingga autoscaler secara otomatis melakukan **Scale-Out** menggunakan `--no-recreate` tanpa memutus koneksi aktif. Setelah beban berakhir dan melewati masa cooldown, autoscaler otomatis melakukan **Scale-In** kembali ke 2 kontainer demi efisiensi sumber daya."*

---

### SEGMEN 5 — PRAKTEK SOAL 4: Uji Sharding (Otomatis Menambah & Mengurangi)

**Kriteria UAS:**
> *Uji sharding (otomatis mengurangi dan menambah).*

#### Langkah Praktek (Rekam Terminal + Penjelasan JSON):

**Langkah 4.1 — Tampilkan Kondisi Awal (2 Shard: `shard_1` & `shard_2`):**
```powershell
curl.exe -s http://localhost:8080/api/orders/shards | python -m json.tool
```
Tunjukkan bagian penting:
- `"active_shard_count": 2`
- `"policy"`: `"scale_out_rows": 10`, `"scale_in_rows": 4`, `"auto_enabled": true`
- `"shards"`: `shard_1` dan `shard_2` (masing-masing punya schema terpisah di PostgreSQL: `pg_schema:shard_1`, `pg_schema:shard_2`).

**Langkah 4.2 — Uji OTOMATIS MENAMBAH SHARD (Auto Scale-Out + Live Rebalance):**
Suntik 24 pesanan lintas konser agar jumlah baris melewati batas `scale_out_rows = 10`:
```powershell
curl.exe -s -X POST http://localhost:8080/api/orders/shards/demo-burst -H "Content-Type: application/json" -d "{\"count\":24}" | python -m json.tool
```
Sorot hasilnya di layar:
- `"active_shard_count"` **otomatis naik dari `2` menjadi `3`** (`shard_1`, `shard_2`, **`shard_3`**)!
- Data order & tiket tersebar merata ke ketiga shard.
- Di bagian `"history"` tercatat alasan **`AUTO SCALE-OUT: shard mencapai > 10 baris`** beserta jumlah **`migrated_orders`**!

*(Opsional pembuktian langsung di dalam PostgreSQL — sangat mengesankan dosen!)*:
```powershell
docker exec ticketwar-pg-coordinator-1 psql -U ticketwar -d ticketwar_db -c "SELECT 'shard_1' AS shard, count(*) FROM shard_1.orders UNION ALL SELECT 'shard_2', count(*) FROM shard_2.orders UNION ALL SELECT 'shard_3', count(*) FROM shard_3.orders;"
```

**Langkah 4.3 — Uji OTOMATIS MENGURANGI SHARD (Auto Scale-In + Drain 0% Data Loss):**
Hapus 22 pesanan sehingga rata-rata baris turun di bawah `scale_in_rows = 4`:
```powershell
curl.exe -s -X POST http://localhost:8080/api/orders/shards/demo-prune -H "Content-Type: application/json" -d "{\"count\":22}" | python -m json.tool
```
Sorot hasilnya di layar:
- `"active_shard_count"` **otomatis turun dari `3` kembali ke `2`** (`shard_1` dan `shard_2`)!
- Sisa data yang ada di `shard_3` otomatis dipindahkan (**drain**) kembali ke `shard_1` dan `shard_2` sehingga **0% data hilang** (`total_orders` tetap persis sesuai sisa!).
- Di bagian `"history"` tercatat **`AUTO SCALE-IN`**!

**Naskah Penjelasan Soal 4:**
> *"Sistem kami menerapkan Dynamic Horizontal Sharding yang memantau jumlah baris tiap shard secara real-time. Saat jumlah transaksi melewati ambang batas (`scale_out_rows`), Shard Manager secara otomatis membuat shard baru (`shard_3`) dan memigrasikan sebagian data agar beban merata. Sebaliknya, saat volume data menyusut di bawah ambang batas, seluruh sisa data pada shard berlebih otomatis di-drain kembali ke shard utama sebelum shard dinonaktifkan tanpa kehilangan satu baris data pun."*

---

### SEGMEN 6 — PRAKTEK SOAL 5: Uji Disaster Recovery (Entri PC 1 → Tunggu 1 Menit → Matikan PC 1 → Cek PC 2)

**Kriteria UAS:**
> *Uji disaster recovery (entri data di pc 1, menunggu 1 menit, matikan pc 1, dan tes kelengkapan data di pc 2).*

#### Persiapan (Rekam PC 1 dan PC 2):
- Pastikan **PC 1** (`http://192.168.1.10:8080`) dan **PC 2** (`http://192.168.1.20:8080`) keduanya sudah running `docker compose up -d` di jaringan Wi-Fi/hotspot yang sama.
- Di **PC 1**, jalankan agen replikasi lintas-mesin (`backup/drp_sync.py`) di terminal:
  ```powershell
  python backup/drp_sync.py --source http://localhost:8080 --target http://192.168.1.20:8080 --interval 5
  ```
  *(Terlihat log `Synced OK | checksum=...` setiap 5 detik — artinya RPO kita ≤ 5 detik!).*

#### Langkah Praktek (Ikuti Urutan Soal Persis!):

**Langkah 5.1 — Entri Data Baru di PC 1:**
1. Buka browser di **PC 1** (`http://localhost:8080`).
2. **Daftar akun baru** (contoh username: **`mahasiswa_uas`**, email: **`uas@uinsa.ac.id`**, password: **`uas123`**) agar data barunya sangat unik dan mudah dibuktikan ke dosen!
3. **Login** dengan akun **`mahasiswa_uas`** tersebut di PC 1.
4. **Pesan 2 tiket** konser `Coldplay` (CAT 1) di PC 1 → tunggu sampai status **Lunas** dan **E-Ticket + nomor kursi + kode invoice** tampil di layar. Catat nomor invoice-nya (misal `INV-17968...-ABCD`).

**Langkah 5.2 — Menunggu 1 Menit (Tunjukkan Timer / Jam di Layar):**
1. Tunjukkan jam komputer / stopwatch selama **1 menit** (bisa dipercepat/timelapse sedikit saat editing video sambil tetap memperlihatkan log `drp_sync.py` di terminal PC 1 melakukan sinkronisasi & menampilkan **checksum** yang identik).
2. Jelaskan selama menunggu: *"Selama jeda 1 menit ini, agen DRP menyinkronkan seluruh Reference Table (`users`, `concerts`, `ticket_categories`, `audit_logs`) beserta seluruh Sharded Tables (`orders` & `tickets`) secara berkala tiap 5 detik ke PC 2, serta menyimpan arsip snapshot lokal."*

**Langkah 5.3 — Matikan PC 1 Total:**
1. Matikan seluruh layanan di PC 1 (`docker compose down`) **ATAU** langsung **Shutdown / matikan Wi-Fi PC 1** (lebih dramatis & autentik untuk video UAS!).
2. Coba akses `http://192.168.1.10:8080` dari browser → tunjukkan **`This site can't be reached`** (bukti PC 1 benar-benar mati!).

**Langkah 5.4 — Tes Kelengkapan Data di PC 2:**
1. Pindah ke **PC 2** (buka browser `http://localhost:8080` atau dari browser lain buka `http://192.168.1.20:8080`).
2. **Login menggunakan akun baru `mahasiswa_uas` / `uas123`** yang tadi dibuat di PC 1 → **BERHASIL LOGIN!** (bukti tabel `users` 100% tereplikasi).
3. Buka menu **"Tiket Saya"** (`/tickets`) → tunjukkan **nomor invoice, nomor kursi, dan QR E-Ticket yang persis sama** dengan yang baru dibeli di PC 1 1 menit lalu!
4. *(Opsional tambahan)* Cek via `curl.exe http://localhost:8080/api/orders/shards` di PC 2 → tunjukkan jumlah order & shard di PC 2 **100% identik** dengan PC 1 sebelum mati.

**Naskah Penjelasan Soal 5:**
> *"Meskipun PC 1 sebagai server utama telah dimatikan total, seluruh data yang baru saja di-entri — mulai dari akun `mahasiswa_uas`, riwayat transaksi, hingga E-Ticket beserta nomor kursinya — tersedia 100% utuh di PC 2. Dengan demikian target RPO di bawah 1 menit dan kontinuitas layanan Disaster Recovery Plan berhasil dibuktikan."*

---

### SEGMEN 7 — Penutup (30 Detik)

**Naskah Penutup:**
> *"Demikian demonstrasi seluruh 5 kriteria pengujian arsitektur cloud pada sistem TicketWar: Stateless Login lintas replika #4 & #5, Edge CDN caching (MISS ke HIT), Autoscaling dinamis (Scale-Out & Scale-In), Dynamic Database Sharding otomatis, serta Disaster Recovery lintas 2 PC dengan kelengkapan data 100%. Terima kasih, wassalamu'alaikum warahmatullahi wabarakatuh."*

---

## 🛠️ Troubleshooting Cepat Saat Hari-H Rekaman

| Masalah | Solusi Cepat |
|---|---|
| `docker compose up` error `.env not found` | Jalankan `copy .env.example .env` di folder root proyek. |
| `docker compose up` error port `8080` / `5432` / `6379` bentrok | Matikan aplikasi lain yang pakai port tersebut (misal XAMPP/PostgreSQL lokal), atau ubah port host di `docker-compose.yml`. |
| PC 1 tidak bisa menghubungi PC 2 saat Soal #5 | Pastikan keduanya di Wi-Fi/hotspot yang sama (matikan AP Isolation jika pakai Wi-Fi kampus — **paling aman pakai Hotspot HP sendiri!**), lalu buka Firewall port `8080` di PC 2. |
| Saat Soal #3 autoscaler belum naik saat k6 jalan | Pastikan kuota tiket sudah di-reset ke `5000` (kalau kuota `0`, order langsung dibalas `400 Sold Out` dan tidak masuk `order_queue`). |
| Komputer lab tiba-tiba Docker bermasalah / tidak ada Docker | Gunakan **Plan B (Mode Native tanpa Docker)**: jalankan `.\start-native.ps1` lalu demo seluruh 5 soal langsung dari web **`http://localhost:8080/monitor`**! |

---

## ⚡ CHEAT SHEET PERINTAH URUT: LAPTOP 1 vs LAPTOP 2 (Copy-Paste Langsung)

> **Asumsi jaringan**: Laptop 1 & Laptop 2 tersambung ke **1 Hotspot HP / Wi-Fi yang sama**.
> Ganti `192.168.43.20` dengan IP asli Laptop 2 hasil `ipconfig`, dan `192.168.43.10` dengan IP asli Laptop 1.

### FASE A — PERSIAPAN AWAL (Lakukan di KEDUA Laptop)

#### 💻 Di LAPTOP 1 (Primary)
```powershell
# 1. Clone repo & masuk folder
git clone <URL_REPO_GITHUB> war-ticket
cd war-ticket

# 2. Buat file .env dari template
copy .env.example .env

# 3. Cek IP Laptop 1 (catat IPv4 Address, misal 192.168.43.10)
ipconfig

# 4. Build & nyalakan seluruh stack Docker
docker compose up -d --build

# 5. Pastikan semua kontainer healthy / Up
docker compose ps
```

#### 💻 Di LAPTOP 2 (Backup / Failover)
```powershell
# 1. Clone repo yang SAMA & masuk folder
git clone <URL_REPO_GITHUB> war-ticket
cd war-ticket

# 2. Buat file .env (pastikan JWT_SECRET_KEY & DRP_SYNC_SECRET SAMA PERSIS dengan Laptop 1!)
copy .env.example .env

# 3. Cek IP Laptop 2 (catat IPv4 Address, misal 192.168.43.20)
ipconfig

# 4. Buka Windows Firewall port 8080 (jalankan PowerShell sebagai Administrator)
New-NetFirewallRule -DisplayName "TicketWar Port 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow

# 5. Build & nyalakan seluruh stack Docker di Laptop 2
docker compose up -d --build

# 6. Pastikan semua kontainer Up
docker compose ps
```

#### ✅ Tes Koneksi Antar Laptop (Jalankan di LAPTOP 1)
```powershell
curl.exe http://192.168.43.20:8080/api/health
# Wajib muncul: {"status":"ok", ...} -> berarti Laptop 1 & Laptop 2 sudah terhubung!
```

---

### FASE B — SOAL 1 s/d SOAL 4 (Semua Dilakukan di LAPTOP 1)

#### 💻 LAPTOP 1 — Soal 1 (Manual Scale ke 2 → Login → Matikan #1&#2 → Nyalakan #4&#5)
```powershell
# 1. Scale ke 2
docker compose up -d --scale auth-service=2 --scale order-service=2 --scale worker=2 --no-recreate
docker compose ps

# 2. [DI BROWSER LAPTOP 1] Buka http://localhost:8080/login -> Login: johndoe / user123

# 3. Buat sampai kontainer #5, lalu matikan #1, #2, #3 (sisa #4 & #5 saja yang hidup!)
docker compose up -d --scale auth-service=5 --scale order-service=5 --scale worker=5 --no-recreate
docker stop ticketwar-auth-service-1 ticketwar-auth-service-2 ticketwar-auth-service-3
docker stop ticketwar-order-service-1 ticketwar-order-service-2 ticketwar-order-service-3
docker stop ticketwar-worker-1 ticketwar-worker-2 ticketwar-worker-3
docker compose ps

# 4. [DI BROWSER LAPTOP 1] Tunggu 5 detik -> Refresh (F5) -> TETAP LOGIN!
#    Buka /tickets & pesan 1 tiket -> cek X-Server-ID di DevTools & log worker #4/#5:
docker logs --tail 5 ticketwar-worker-4
docker logs --tail 5 ticketwar-worker-5

# 5. Kembalikan ke 2 replika sebelum masuk Soal 2
docker compose up -d --scale auth-service=2 --scale order-service=2 --scale worker=2 --remove-orphans
```

#### 💻 LAPTOP 1 — Soal 2 (Uji CDN: MISS → HIT)
```powershell
# Request 1 -> X-Cache-Status: MISS
curl.exe -s -o NUL -w "Status:%{http_code} | Waktu:%{time_total}s\n" -D - http://localhost:8080/api/catalog/concerts

# Request 2 (< 15 detik) -> X-Cache-Status: HIT (waktu jauh lebih cepat!)
curl.exe -s -o NUL -w "Status:%{http_code} | Waktu:%{time_total}s\n" -D - http://localhost:8080/api/catalog/concerts
```

#### 💻 LAPTOP 1 — Soal 3 (Uji Autoscaling: Auto Nambah & Auto Mengurangi)
```powershell
# Siapkan kuota besar agar antrean masuk ke Redis order_queue
docker exec ticketwar-pg-coordinator-1 psql -U ticketwar -d ticketwar_db -c "UPDATE ticket_categories SET total_quota=5000, available_quota=5000;"
docker exec ticketwar-redis-master-1 redis-cli SET quota:1 5000
docker exec ticketwar-redis-master-1 redis-cli SET quota:3 5000

# [TERMINAL A di Laptop 1] Pantau autoscaler live:
docker compose logs -f autoscaler

# [TERMINAL B di Laptop 1] Tembak beban dengan k6 via Docker:
docker run --rm -v "${PWD}/load-test:/scripts" --network=ticketwar_net -e TARGET_URL=http://nginx-gateway/api grafana/k6 run --vus 150 --duration 40s /scripts/war-test.js

# [TERMINAL C di Laptop 1] Cek jumlah kontainer saat beban naik (Scale-Out) & 30 dtk setelah selesai (Scale-In):
docker compose ps worker order-service
```

#### 💻 LAPTOP 1 — Soal 4 (Uji Sharding: Otomatis Menambah & Mengurangi)
```powershell
# 1. Lihat awal (2 shard)
curl.exe -s http://localhost:8080/api/orders/shards

# 2. Tambah 24 data -> OTOMATIS naik jadi 3 shard!
curl.exe -s -X POST http://localhost:8080/api/orders/shards/demo-burst -H "Content-Type: application/json" -d "{\"count\":24}"

# 3. Hapus 22 data -> OTOMATIS turun jadi 2 shard (sisa data 100% utuh)!
curl.exe -s -X POST http://localhost:8080/api/orders/shards/demo-prune -H "Content-Type: application/json" -d "{\"count\":22}"
```

---

### FASE C — SOAL 5: DISASTER RECOVERY (LAPTOP 1 → TUNGGU 1 MENIT → MATIKAN LAPTOP 1 → CEK LAPTOP 2)

#### 1️⃣ Di LAPTOP 1 — Nyalakan Agen Replikasi ke Laptop 2 (ganti IP sesuai IP Laptop 2!)
- **Jika Laptop 1 punya Python** (`pip install requests` jika belum):
  ```powershell
  python backup/drp_sync.py --source http://localhost:8080 --target http://192.168.43.20:8080 --interval 5
  ```
- **Jika Laptop 1 TIDAK punya Python (langsung pakai Docker!)**:
  ```powershell
  docker run --rm -v "${PWD}/backup:/backup" ticketwar-order-service python /backup/drp_sync.py --source http://host.docker.internal:8080 --target http://192.168.43.20:8080 --interval 5
  ```
  *(Pastikan di terminal muncul `Synced OK | checksum=...` setiap 5 detik!)*

#### 2️⃣ Di LAPTOP 1 — Entri Data Baru di Browser (`http://localhost:8080`)
1. Klik **Daftar** → buat akun baru: username `mahasiswa_uas`, email `uas@uinsa.ac.id`, password `uas123`.
2. **Login** pakai `mahasiswa_uas` / `uas123`.
3. Pilih konser **Coldplay** → klik **Ikuti War Tiket** → beli **2 tiket CAT 1** → tunggu sampai **E-Ticket & nomor invoice** muncul.

#### 3️⃣ Tunggu 1 Menit (Tunjukkan Jam & Log `Synced OK` di Terminal Laptop 1)
- Biarkan berjalan selama **60 detik** sambil menunjukkan log `Synced OK` & `checksum` di layar.

#### 4️⃣ Di LAPTOP 1 — Matikan Laptop 1 Total!
- Matikan Laptop 1 (Shutdown / putus Wi-Fi), **atau** matikan seluruh kontainer:
  ```powershell
  docker compose down
  ```
- Coba refresh `http://192.168.43.10:8080` → tunjukkan error **server tidak bisa dijangkau** (PC 1 benar-benar mati).

#### 5️⃣ Di LAPTOP 2 — Tes Kelengkapan Data!
1. Buka browser di **Laptop 2**: `http://localhost:8080/login`.
2. Login dengan akun **`mahasiswa_uas`** / **`uas123`** yang tadi dibuat di Laptop 1 → **BERHASIL MASUK!**
3. Klik menu **"Tiket Saya"** (`/tickets`) → tunjukkan **2 E-Ticket, nomor kursi, dan nomor invoice yang 100% SAMA** dengan yang di-entri di Laptop 1!
4. Cek juga lewat terminal di Laptop 2:
   ```powershell
   curl.exe -s http://localhost:8080/api/orders/shards
   ```
   Tunjukkan seluruh jumlah order di shard Laptop 2 **100% lengkap**.
