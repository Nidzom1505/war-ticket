// ==============================================================================
// TicketWar – Grafana k6 Extreme Stress Test (1 s/d 1.000 VU)
// Sesuai Dokumen Bab 5.3 (1, 10, 50, 100, 200, 400, 600, 800, 1000 VU -> 0 VU)
// ==============================================================================
import http from 'k6/http';
import { check, sleep } from 'k6';

http.setResponseCallback(http.expectedStatuses(200, 201, 202, 400));

export const options = {
  stages: [
    { duration: '20s', target: 50 },
    { duration: '20s', target: 100 },
    { duration: '30s', target: 200 },
    { duration: '30s', target: 400 },
    { duration: '30s', target: 600 },
    { duration: '30s', target: 800 },
    { duration: '45s', target: 1000 },
    { duration: '60s', target: 0 }, // Cooldown & Scale-In
  ],
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<2000'],
  },
};

const BASE_URL = __ENV.TARGET_URL || 'http://localhost:8080/api';

export function setup() {
  const res = http.post(
    `${BASE_URL}/auth/login`,
    JSON.stringify({ username: 'johndoe', password: 'user123' }),
    { headers: { 'Content-Type': 'application/json' } }
  );
  return { token: res.json('token') };
}

export default function (data) {
  const headers = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${data.token}`,
  };
  http.get(`${BASE_URL}/catalog/concerts`, { headers });
  const catId = Math.random() < 0.5 ? 1 : 3;
  const r = http.post(`${BASE_URL}/orders/reserve`, JSON.stringify({ category_id: catId, quantity: 1 }), { headers });
  check(r, { 'reserve ok/soldout': (x) => x.status === 202 || x.status === 400 });
  http.get(`${BASE_URL}/tickets/mine`, { headers });
  sleep(Math.random() * 0.5 + 0.2);
}
