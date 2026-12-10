// ==============================================================================
// TicketWar – Grafana k6 Load Test (1 s/d 500 VU)
// Sesuai Dokumen Bab 5.1 & 5.2 (5 langkah pembeli nyata + thresholds p(95))
// ==============================================================================
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

const ticketsReserved = new Counter('tickets_reserved_202');
const ticketsSoldOut  = new Counter('tickets_sold_out_400');
const reserveDuration = new Trend('reserve_response_time_ms');
const successRate     = new Rate('reserve_success_rate');

http.setResponseCallback(http.expectedStatuses(200, 201, 202, 400));

export const options = {
  stages: [
    { duration: '15s', target: 10 },
    { duration: '20s', target: 50 },
    { duration: '30s', target: 100 },
    { duration: '30s', target: 200 },
    { duration: '30s', target: 300 },
    { duration: '30s', target: 400 },
    { duration: '30s', target: 500 },
    { duration: '30s', target: 500 },
    { duration: '30s', target: 0 }, // Ramp-down untuk mengamati Scale-In
  ],
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<2000'],
  },
};

const BASE_URL = __ENV.TARGET_URL || 'http://localhost:8080/api';

// 1. Autentikasi 1x per sesi (Pure Stateless JWT)
export function setup() {
  const loginRes = http.post(
    `${BASE_URL}/auth/login`,
    JSON.stringify({ username: 'johndoe', password: 'user123' }),
    { headers: { 'Content-Type': 'application/json' } }
  );
  check(loginRes, { 'POST /api/auth/login 200': (r) => r.status === 200 });
  return { token: loginRes.json('token') };
}

export default function (data) {
  const headers = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${data.token}`,
  };

  // 2. Cek Katalog & Kuota (CDN / Edge Cache)
  const catRes = http.get(`${BASE_URL}/catalog/concerts`, { headers });
  check(catRes, { 'GET /api/catalog/concerts 200': (r) => r.status === 200 });

  // 3. Think Time (1-3 detik per Dokumen Bab 5.1)
  sleep(Math.random() * 2 + 1);

  // 4. Pengajuan Pesanan (War Tiket -> Redis Queue & Distributed Lock)
  const categoryId = Math.random() < 0.5 ? 1 : 3; // Sebar ke Concert 1 (Shard 1) & Concert 2 (Shard 2)
  const t0 = Date.now();
  const res = http.post(
    `${BASE_URL}/orders/reserve`,
    JSON.stringify({ category_id: categoryId, quantity: 1 }),
    { headers }
  );
  reserveDuration.add(Date.now() - t0);

  if (res.status === 202) {
    ticketsReserved.add(1);
    successRate.add(true);
  } else if (res.status === 400) {
    ticketsSoldOut.add(1);
    successRate.add(true);
  } else {
    successRate.add(false);
  }

  check(res, { 'POST /api/orders/reserve 202 or 400': (r) => r.status === 202 || r.status === 400 });

  // 5. Pemantauan Status & Unduh E-Ticket
  const tickRes = http.get(`${BASE_URL}/tickets/mine`, { headers });
  check(tickRes, { 'GET /api/tickets/mine 200': (r) => r.status === 200 });
}
