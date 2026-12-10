<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import api from '@/api'

const status = ref(null)
const error = ref('')
const busy = ref('')
const logMsg = ref('')

// UAS 1 verify result
const statelessResult = ref(null)

// UAS 2 CDN test result
const cdnTestLog = ref([])
const posterSrc = ref('/cdn/coldplay-stage.svg')

// UAS 5 DRP peer input
const peerUrlInput = ref('')
const drpAutoSync = ref(true)

let timer = null

async function fetchStatus() {
  try {
    const { data } = await axios.get('/admin/cluster/status')
    status.value = data
    if (!peerUrlInput.value && data.drp?.config?.peer_url) {
      peerUrlInput.value = data.drp.config.peer_url
    }
    drpAutoSync.value = Boolean(data.drp?.config?.auto_sync)
    error.value = ''
  } catch (err) {
    error.value = 'Control API (/admin/cluster/status) hanya aktif saat dijalankan via Native Runner (python native_runner/cluster.py).'
  }
}

onMounted(() => {
  fetchStatus()
  timer = setInterval(fetchStatus, 2500)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})

async function runAction(label, fn) {
  busy.value = label
  logMsg.value = ''
  try {
    const res = await fn()
    logMsg.value = `✅ ${label}: berhasil`
    await fetchStatus()
    return res
  } catch (err) {
    logMsg.value = `❌ ${label}: ${err.response?.data?.error || err.message}`
  } finally {
    busy.value = ''
  }
}

// ── UAS 1 Actions ──
const uas1Scale2 = () => runAction('Manual Scale ke 2 (#1 & #2)', () =>
  axios.post('/admin/cluster/uas1-preset', { preset: 'scale_2' })
)
const uas1Switch45 = () => runAction('Matikan #1&#2 -> Nyalakan #4&#5', () =>
  axios.post('/admin/cluster/uas1-preset', { preset: 'switch_4_5' })
)
const toggleSlot = (service, slot, alive) => runAction(`${alive ? 'Stop' : 'Start'} ${service}-${slot}`, () =>
  axios.post('/admin/cluster/instance', { service, slot, action: alive ? 'stop' : 'start' })
)
async function testStatelessAuth() {
  try {
    const res = await api.get('/auth/me')
    statelessResult.value = {
      ok: true,
      servedBy: res.headers['x-server-id'] || res.data.served_by,
      nodeRole: res.data.node_role,
      user: res.data.user?.username,
      role: res.data.user?.role,
      time: new Date().toLocaleTimeString('id-ID'),
    }
  } catch (err) {
    statelessResult.value = {
      ok: false,
      error: err.response?.data?.error || err.message,
      time: new Date().toLocaleTimeString('id-ID'),
    }
  }
}

// ── UAS 2 CDN Actions ──
async function testCdnHit(targetUrl) {
  const t0 = performance.now()
  const res = await axios.get(targetUrl)
  const ms = (performance.now() - t0).toFixed(1)
  cdnTestLog.value.unshift({
    time: new Date().toLocaleTimeString('id-ID'),
    url: targetUrl,
    cacheStatus: res.headers['x-cache-status'] || 'N/A',
    edge: res.headers['x-cdn-edge'] || '-',
    age: res.headers['x-cdn-age'] || '0',
    serverMs: res.headers['x-response-time-ms'] || ms,
    clientMs: ms,
  })
  cdnTestLog.value = cdnTestLog.value.slice(0, 8)
  await fetchStatus()
}
const purgeCdn = () => runAction('Purge Edge CDN Cache', async () => {
  await axios.post('/admin/cdn/purge')
  posterSrc.value = `/cdn/coldplay-stage.svg?v=${Date.now()}`
})

// ── UAS 3 Autoscaler Actions ──
const toggleAutoscaler = () => runAction('Toggle Autoscaler', () =>
  axios.post('/admin/cluster/autoscaler', { enabled: !status.value?.autoscaler?.config?.enabled })
)
const simulateWarLoad = () => runAction('Suntik 45 Antrean War Tiket (Autoscaling Demo)', () =>
  axios.post('/admin/cluster/simulate-load', { count: 45, worker_delay_ms: 250 })
)

// ── UAS 4 Dynamic Sharding Actions ──
const burstShards = () => runAction('Suntik 12 Order (Auto-Add Shard)', () =>
  api.post('/orders/shards/demo-burst', { count: 12 })
)
const pruneShards = () => runAction('Hapus 10 Order (Auto-Remove Shard)', () =>
  api.post('/orders/shards/demo-prune', { count: 10 })
)
const manualScaleShard = (n) => runAction(`Manual Rebalance ke ${n} Shard`, () =>
  api.post('/orders/shards/scale', { target_shards: n })
)

// ── UAS 5 DRP Actions ──
const saveDrpPeer = () => runAction('Simpan Konfigurasi DRP Peer', () =>
  axios.post('/admin/drp/config', { peer_url: peerUrlInput.value, auto_sync: drpAutoSync.value, interval_sec: 5 })
)
const syncDrpNow = () => runAction('Replikasi Snapshot ke PC 2 Sekarang', () =>
  axios.post('/admin/drp/sync-now')
)
</script>

<template>
  <div class="space-y-6">
    <!-- Header -->
    <div class="card p-6 bg-gradient-to-r from-slate-900 to-primary-900 text-white">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div>
          <span class="px-2.5 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider bg-white/15">
            Node Role: {{ status?.node_role?.toUpperCase() || '...' }}
          </span>
          <h1 class="text-2xl font-extrabold mt-2">☁️ Panel Kontrol Arsitektur Cloud & Uji UAS</h1>
          <p class="text-slate-300 text-sm mt-1">
            Pantau & uji 5 kriteria UAS secara langsung (Microservices, Stateless Login, CDN, Autoscaling, Dynamic Sharding, DRP 2 PC)
          </p>
        </div>
        <div v-if="status" class="text-right text-xs font-mono bg-black/30 rounded-xl px-4 py-3 space-y-1">
          <div>URL LAN: <span class="text-amber-300">{{ status.public_url }}</span></div>
          <div>CPU: <span class="text-emerald-300">{{ status.metrics.cpu_percent }}%</span> · Queue: <span class="text-sky-300">{{ status.metrics.queue_length }}</span> · RPS: <span class="text-pink-300">{{ status.metrics.rps }}</span></div>
          <div>DB Backend: <span class="text-purple-300">{{ status.db_backend }}</span></div>
        </div>
      </div>
      <div v-if="logMsg" class="mt-4 px-3 py-2 rounded-lg bg-white/10 text-sm">{{ logMsg }}</div>
    </div>

    <div v-if="error" class="card p-6 border-l-4 border-amber-500 text-amber-800 bg-amber-50 text-sm">
      {{ error }}
    </div>

    <template v-if="status">
      <!-- ═════════════════════ SOAL UAS 1: MANUAL SCALE & STATELESS LOGIN ═════════════════════ -->
      <section class="card p-6">
        <div class="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 class="text-lg font-bold text-gray-900">1️⃣ Uji Manual Scale & Stateless Login (Zero Session Loss)</h2>
            <p class="text-xs text-gray-500">Scale ke 2 (#1&#2) → Login di web → Matikan #1&#2 & nyalakan #4&#5 → Klik Cek Sesi (tidak boleh logout!)</p>
          </div>
          <div class="flex flex-wrap gap-2">
            <button @click="uas1Scale2" :disabled="!!busy" class="btn-outline text-xs px-3 py-2">Scale ke 2 (#1 & #2)</button>
            <button @click="uas1Switch45" :disabled="!!busy" class="btn-accent text-xs px-3 py-2">Matikan #1&#2 → Nyalakan #4&#5</button>
            <button @click="testStatelessAuth" class="btn-primary text-xs px-3 py-2">🔐 Cek Sesi Stateless (/api/auth/me)</button>
          </div>
        </div>

        <div v-if="statelessResult" class="mb-4 p-3 rounded-xl text-sm"
             :class="statelessResult.ok ? 'bg-emerald-50 border border-emerald-200 text-emerald-800' : 'bg-red-50 border border-red-200 text-red-700'">
          <template v-if="statelessResult.ok">
            ✅ <strong>TETAP LOGIN (Stateless JWT Valid)!</strong> User: <b>{{ statelessResult.user }}</b> ({{ statelessResult.role }}) · Dilayani oleh: <span class="font-mono font-bold bg-emerald-200/70 px-1.5 py-0.5 rounded">{{ statelessResult.servedBy }}</span> ({{ statelessResult.nodeRole }}) · {{ statelessResult.time }}
          </template>
          <template v-else>
            ❌ Belum login / token ditolak: {{ statelessResult.error }} ({{ statelessResult.time }})
          </template>
        </div>

        <div class="overflow-x-auto">
          <table class="w-full text-sm text-left">
            <thead>
              <tr class="border-b text-xs uppercase text-gray-400">
                <th class="py-2">Microservice</th>
                <th class="py-2">Aktif</th>
                <th class="py-2">Slot #1 – #5 (Klik untuk Start/Stop Manual)</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-gray-100">
              <tr v-for="(svcData, svcName) in status.services" :key="svcName">
                <td class="py-2.5 font-semibold text-gray-800 font-mono">{{ svcName }}</td>
                <td class="py-2.5">
                  <span class="px-2 py-0.5 rounded-full text-xs font-bold bg-primary-50 text-primary-700">{{ svcData.active_count }}</span>
                </td>
                <td class="py-2.5">
                  <div class="flex flex-wrap gap-1.5">
                    <button
                      v-for="slot in 5" :key="slot"
                      @click="toggleSlot(svcName, slot, svcData.instances.some(i => i.slot === slot && i.alive))"
                      class="px-2.5 py-1 rounded-lg text-xs font-mono font-semibold border transition"
                      :class="svcData.instances.some(i => i.slot === slot && i.alive)
                        ? 'bg-emerald-500 text-white border-emerald-600 hover:bg-emerald-600'
                        : 'bg-gray-100 text-gray-400 border-gray-200 hover:bg-gray-200'">
                      #{{ slot }} {{ svcData.instances.some(i => i.slot === slot && i.alive) ? 'ON' : 'OFF' }}
                    </button>
                    <span v-if="svcData.instances.some(i => i.slot > 5 && i.alive)" class="px-2 py-1 rounded-lg text-xs font-mono bg-indigo-100 text-indigo-700">
                      +{{ svcData.instances.filter(i => i.slot > 5 && i.alive).length }} extra
                    </span>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ═════════════════════ SOAL UAS 2: UJI CDN ═════════════════════ -->
      <section class="card p-6">
        <div class="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 class="text-lg font-bold text-gray-900">2️⃣ Uji CDN (Edge Cache HIT / MISS & Latensi)</h2>
            <p class="text-xs text-gray-500">Request ke-1 = <b>MISS</b> (ambil dari origin), Request ke-2 dst = <b>HIT</b> (langsung dari Edge CDN Cache)</p>
          </div>
          <div class="flex flex-wrap gap-2">
            <button @click="testCdnHit('/cdn/coldplay-stage.svg')" class="btn-primary text-xs px-3 py-2">⚡ Uji Asset Poster CDN</button>
            <button @click="testCdnHit('/api/catalog/concerts')" class="btn-outline text-xs px-3 py-2">⚡ Uji API Catalog Cache</button>
            <button @click="purgeCdn" class="btn text-xs px-3 py-2 bg-red-50 text-red-600 hover:bg-red-100 rounded-lg">🗑️ Purge Cache</button>
          </div>
        </div>

        <div class="grid sm:grid-cols-4 gap-3 mb-4 text-center">
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-xs text-gray-400">Edge Node</div>
            <div class="font-mono text-xs font-bold text-gray-800 mt-1">{{ status.cdn.edge_node }}</div>
          </div>
          <div class="p-3 rounded-xl bg-emerald-50 border border-emerald-100">
            <div class="text-xs text-emerald-600">Cache HIT</div>
            <div class="text-2xl font-extrabold text-emerald-700">{{ status.cdn.hits }}</div>
          </div>
          <div class="p-3 rounded-xl bg-amber-50 border border-amber-100">
            <div class="text-xs text-amber-600">Cache MISS</div>
            <div class="text-2xl font-extrabold text-amber-700">{{ status.cdn.misses }}</div>
          </div>
          <div class="p-3 rounded-xl bg-primary-50 border border-primary-100">
            <div class="text-xs text-primary-600">Hit Ratio</div>
            <div class="text-2xl font-extrabold text-primary-700">{{ status.cdn.hit_ratio_pct }}%</div>
          </div>
        </div>

        <div v-if="cdnTestLog.length" class="overflow-x-auto">
          <table class="w-full text-xs font-mono text-left">
            <thead>
              <tr class="border-b text-gray-400">
                <th class="py-1.5">Waktu</th>
                <th class="py-1.5">Resource</th>
                <th class="py-1.5">X-Cache-Status</th>
                <th class="py-1.5">Age (s)</th>
                <th class="py-1.5">Server Time (ms)</th>
              </tr>
            </thead>
            <tbody class="divide-y">
              <tr v-for="(item, idx) in cdnTestLog" :key="idx">
                <td class="py-1.5">{{ item.time }}</td>
                <td class="py-1.5">{{ item.url }}</td>
                <td class="py-1.5">
                  <span class="px-2 py-0.5 rounded font-bold"
                        :class="item.cacheStatus === 'HIT' ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'">
                    {{ item.cacheStatus }}
                  </span>
                </td>
                <td class="py-1.5">{{ item.age }}s</td>
                <td class="py-1.5 font-bold">{{ item.serverMs }} ms</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ═════════════════════ SOAL UAS 3: UJI AUTOSCALING ═════════════════════ -->
      <section class="card p-6">
        <div class="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 class="text-lg font-bold text-gray-900">3️⃣ Uji Autoscaling Dinamis (Auto Scale-Out & Scale-In)</h2>
            <p class="text-xs text-gray-500">Evaluasi tiap {{ status.autoscaler.config.interval_sec }}s · Scale-Out saat Queue ≥ {{ status.autoscaler.config.queue_scale_out }} atau RPS ≥ {{ status.autoscaler.config.rps_scale_out }} · Scale-In otomatis setelah idle</p>
          </div>
          <div class="flex flex-wrap gap-2">
            <button @click="toggleAutoscaler" class="btn-outline text-xs px-3 py-2">
              {{ status.autoscaler.config.enabled ? '⏸️ Pause Autoscaler' : '▶️ Aktifkan Autoscaler' }}
            </button>
            <button @click="simulateWarLoad" :disabled="!!busy" class="btn-accent text-xs px-3 py-2">
              🔥 Suntik Beban 45 Antrean (Demo Auto Scale-Out → Scale-In)
            </button>
          </div>
        </div>

        <div class="grid sm:grid-cols-4 gap-3 mb-4 text-center">
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-xs text-gray-400">Active Workers</div>
            <div class="text-2xl font-extrabold text-primary-700">{{ status.services.worker.active_count }} / {{ status.autoscaler.config.max_workers }}</div>
          </div>
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-xs text-gray-400">Order Replicas</div>
            <div class="text-2xl font-extrabold text-indigo-700">{{ status.services.order.active_count }} / {{ status.autoscaler.config.max_orders }}</div>
          </div>
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-xs text-gray-400">Redis Queue Length</div>
            <div class="text-2xl font-extrabold text-amber-600">{{ status.metrics.queue_length }}</div>
          </div>
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-xs text-gray-400">Keputusan Terakhir</div>
            <div class="text-xs font-mono font-bold text-gray-700 mt-1">{{ status.autoscaler.state.last_decision }}</div>
          </div>
        </div>

        <div v-if="status.autoscaler.state.history.length" class="space-y-1 text-xs font-mono bg-gray-50 p-3 rounded-xl max-h-40 overflow-y-auto">
          <div v-for="(ev, idx) in status.autoscaler.state.history" :key="idx" class="flex justify-between gap-2 border-b border-gray-200/60 pb-1">
            <span>{{ ev.decision }}</span>
            <span class="font-bold text-primary-700">Workers: {{ ev.workers }} | Orders: {{ ev.orders }}</span>
          </div>
        </div>
      </section>

      <!-- ═════════════════════ SOAL UAS 4: UJI SHARDING OTOMATIS ═════════════════════ -->
      <section class="card p-6">
        <div class="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 class="text-lg font-bold text-gray-900">4️⃣ Uji Dynamic Database Sharding (Auto Tambah & Kurang)</h2>
            <p class="text-xs text-gray-500">
              Auto Scale-Out saat shard &gt; {{ status.sharding.policy.scale_out_rows }} order · Auto Scale-In saat rata-rata ≤ {{ status.sharding.policy.scale_in_rows }} order (0% data loss!)
            </p>
          </div>
          <div class="flex flex-wrap gap-2">
            <button @click="burstShards" :disabled="!!busy" class="btn-primary text-xs px-3 py-2">➕ Suntik 12 Order (Auto-Add Shard)</button>
            <button @click="pruneShards" :disabled="!!busy" class="btn text-xs px-3 py-2 bg-amber-100 text-amber-800 hover:bg-amber-200 rounded-lg">➖ Hapus 10 Order (Auto-Remove Shard)</button>
            <button @click="manualScaleShard(2)" :disabled="!!busy" class="btn-outline text-xs px-3 py-2">Reset 2 Shard</button>
          </div>
        </div>

        <div class="grid sm:grid-cols-3 gap-3 mb-4">
          <div v-for="sh in status.sharding.shards" :key="sh.shard_id" class="p-4 rounded-xl border bg-purple-50/60 border-purple-200">
            <div class="flex items-center justify-between">
              <span class="font-mono font-bold text-purple-800">{{ sh.shard_id }}</span>
              <span class="text-xs font-mono text-gray-500">{{ sh.storage }}</span>
            </div>
            <div class="mt-2 flex items-baseline gap-4">
              <div><span class="text-2xl font-extrabold text-purple-900">{{ sh.orders_count }}</span> <span class="text-xs text-gray-500">orders</span></div>
              <div><span class="text-lg font-bold text-indigo-700">{{ sh.tickets_count }}</span> <span class="text-xs text-gray-500">tickets</span></div>
            </div>
          </div>
        </div>

        <div v-if="status.sharding.history.length" class="space-y-1 text-xs font-mono bg-gray-50 p-3 rounded-xl max-h-36 overflow-y-auto">
          <div v-for="(ev, idx) in status.sharding.history" :key="idx" class="flex justify-between gap-2 border-b border-gray-200/60 pb-1">
            <span>{{ ev.reason }}</span>
            <span class="font-bold text-purple-700">{{ ev.from_shards }} → {{ ev.to_shards }} shard (migrated {{ ev.migrated_orders }})</span>
          </div>
        </div>
      </section>

      <!-- ═════════════════════ SOAL UAS 5: UJI DISASTER RECOVERY (PC 1 -> PC 2) ═════════════════════ -->
      <section class="card p-6">
        <div class="mb-4">
          <h2 class="text-lg font-bold text-gray-900">5️⃣ Uji Disaster Recovery (Replikasi Cross-Node PC 1 → PC 2)</h2>
          <p class="text-xs text-gray-500">
            Entri data di PC 1 → tunggu sinkronisasi (otomatis tiap 5 detik, jauh di bawah 1 menit) → matikan PC 1 → cek kelengkapan data di PC 2!
          </p>
        </div>

        <div class="flex flex-wrap items-end gap-3 mb-4">
          <div class="flex-1 min-w-[240px]">
            <label class="label text-xs">URL PC 2 Backup (LAN / Hotspot yang sama)</label>
            <input v-model="peerUrlInput" type="text" placeholder="http://192.168.1.20:8080" class="input text-sm font-mono" />
          </div>
          <label class="flex items-center gap-2 text-sm pb-2 cursor-pointer">
            <input type="checkbox" v-model="drpAutoSync" class="w-4 h-4" />
            <span>Auto-Sync tiap 5 dtk</span>
          </label>
          <button @click="saveDrpPeer" :disabled="!!busy" class="btn-outline text-xs px-4 py-2.5">Simpan Peer</button>
          <button @click="syncDrpNow" :disabled="!!busy || !peerUrlInput" class="btn-primary text-xs px-4 py-2.5">🔄 Sync Sekarang</button>
        </div>

        <div class="grid sm:grid-cols-4 gap-3 text-xs font-mono">
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-gray-400">Status Peer</div>
            <div class="font-bold mt-1" :class="status.drp.state.peer_status.includes('sync') || status.drp.state.peer_status.includes('receiv') ? 'text-emerald-600' : 'text-amber-600'">
              {{ status.drp.state.peer_status }}
            </div>
          </div>
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-gray-400">Checksum Data</div>
            <div class="font-bold text-gray-800 mt-1">{{ status.drp.state.last_checksum || '-' }}</div>
          </div>
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-gray-400">Push / Receive Count</div>
            <div class="font-bold text-primary-700 mt-1">{{ status.drp.state.sync_count }} / {{ status.drp.state.receive_count }}</div>
          </div>
          <div class="p-3 rounded-xl bg-gray-50 border">
            <div class="text-gray-400">Last Sync / Receive</div>
            <div class="font-bold text-gray-700 mt-1 truncate">{{ status.drp.state.last_sync_at || status.drp.state.last_received_at || '-' }}</div>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>
