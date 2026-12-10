/**
 * TicketWar – Axios instance with Pure Stateless JWT interceptor & telemetry headers.
 * Sesuai Dokumen Bab 4.2: baseURL = '/api' -> /api/auth, /api/catalog, /api/orders, /api/tickets
 */
import axios from 'axios'
import { reactive } from 'vue'

export const lastTelemetry = reactive({
  serverId: '-',
  serviceName: '-',
  nodeRole: '-',
  cacheStatus: '-',
  responseTimeMs: '-',
  lastUrl: '',
})

const api = axios.create({
  baseURL: '/api',
  headers: { 'Content-Type': 'application/json' },
  timeout: 15000,
})

// ── Request interceptor: attach Stateless JWT token ────────────────────────
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// ── Response interceptor: record telemetry + handle 401 only ───────────────
api.interceptors.response.use(
  (res) => {
    const h = res.headers || {}
    if (h['x-server-id'] || h['x-served-by']) {
      lastTelemetry.serverId = h['x-server-id'] || h['x-served-by']
    }
    if (h['x-service-name']) lastTelemetry.serviceName = h['x-service-name']
    if (h['x-node-role']) lastTelemetry.nodeRole = h['x-node-role']
    lastTelemetry.cacheStatus = h['x-cache-status'] || '-'
    lastTelemetry.responseTimeMs = h['x-response-time-ms'] || '-'
    lastTelemetry.lastUrl = res.config?.url || ''
    return res
  },
  (err) => {
    // Hanya logout pada 401 (token benar-benar tidak valid/expired),
    // BUKAN saat 502/503 transisi failover antar server!
    if (err.response?.status === 401) {
      localStorage.removeItem('token')
      localStorage.removeItem('user')
      if (window.location.pathname !== '/login') {
        window.location.href = '/login'
      }
    }
    return Promise.reject(err)
  },
)

export default api
