<script setup>
import { ref, onMounted } from 'vue'
import api from '@/api'

const tickets = ref([])
const loading = ref(true)
const error = ref('')
const servedBy = ref('')

async function loadTickets() {
  loading.value = true
  error.value = ''
  try {
    const { data } = await api.get('/tickets/mine')
    tickets.value = data.tickets || []
    servedBy.value = data.served_by || ''
  } catch (err) {
    error.value = err.response?.data?.error || 'Gagal memuat daftar tiket'
  } finally {
    loading.value = false
  }
}

onMounted(loadTickets)

function formatDate(iso) {
  if (!iso) return '-'
  return new Date(iso).toLocaleString('id-ID')
}
</script>

<template>
  <div class="max-w-4xl mx-auto">
    <div class="flex flex-wrap items-center justify-between gap-3 mb-6">
      <div>
        <h1 class="text-2xl font-extrabold text-gray-900">🎟️ Tiket Saya (E-Ticket)</h1>
        <p class="text-sm text-gray-500">
          Diambil lintas seluruh shard aktif oleh <span class="font-mono font-semibold text-primary-600">{{ servedBy || 'ticket-service' }}</span>
        </p>
      </div>
      <button @click="loadTickets" class="btn-outline text-sm px-4 py-2">🔄 Refresh</button>
    </div>

    <div v-if="loading" class="text-center py-16">
      <div class="mx-auto w-10 h-10 border-4 border-primary-200 border-t-primary-600 rounded-full animate-spin" />
    </div>

    <div v-else-if="error" class="p-4 rounded-xl bg-danger-50 text-danger-600 text-sm font-medium">{{ error }}</div>

    <div v-else-if="tickets.length === 0" class="card p-10 text-center text-gray-400">
      <span class="text-4xl block mb-2">🎫</span>
      <p class="font-medium">Belum ada e-ticket. Ikuti War Tiket terlebih dahulu!</p>
      <router-link to="/" class="btn-primary inline-block mt-4 text-sm px-5 py-2">Lihat Konser</router-link>
    </div>

    <div v-else class="space-y-3">
      <div v-for="t in tickets" :key="t.ticket_code" class="card p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div class="flex items-center gap-2 flex-wrap">
            <span class="font-bold text-gray-900 text-lg">{{ t.seat_number }}</span>
            <span class="px-2 py-0.5 rounded-full text-xs font-semibold bg-primary-50 text-primary-700">{{ t.category_name || 'Ticket' }}</span>
            <span class="px-2 py-0.5 rounded-full text-xs font-mono font-semibold bg-purple-100 text-purple-700">{{ t.shard_id }}</span>
          </div>
          <p class="text-xs text-gray-500 mt-1">
            Invoice: <router-link :to="`/orders/${t.invoice_number}`" class="text-primary-600 hover:underline font-mono">{{ t.invoice_number }}</router-link>
            · Diterbitkan: {{ formatDate(t.issued_at) }}
          </p>
          <p class="text-xs font-mono text-gray-600 mt-1">Kode: {{ t.ticket_code }}</p>
        </div>
        <router-link :to="`/orders/${t.invoice_number}`" class="btn-outline text-xs px-3 py-2 shrink-0 text-center">
          Lihat Detail & QR →
        </router-link>
      </div>
    </div>
  </div>
</template>
