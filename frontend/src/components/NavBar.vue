<script setup>
import { useAuthStore } from '@/stores/auth'
import { useRouter } from 'vue-router'
import { lastTelemetry } from '@/api'

const auth   = useAuthStore()
const router = useRouter()

function handleLogout() {
  auth.logout()
  router.push('/login')
}
</script>

<template>
  <nav class="bg-white border-b border-gray-200 sticky top-0 z-50">
    <div class="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
      <div class="flex items-center justify-between h-16 gap-3">

        <!-- Logo + Nav Links -->
        <div class="flex items-center gap-5">
          <router-link to="/" class="flex items-center gap-2 group">
            <span class="text-2xl">🎫</span>
            <span class="text-xl font-extrabold text-primary-700 group-hover:text-primary-500 transition-colors">
              TicketWar
            </span>
          </router-link>

          <div class="hidden md:flex items-center gap-1 text-sm font-medium">
            <router-link to="/" class="px-3 py-1.5 rounded-lg text-gray-600 hover:bg-gray-100">Konser</router-link>
            <router-link v-if="auth.isLoggedIn" to="/tickets" class="px-3 py-1.5 rounded-lg text-gray-600 hover:bg-gray-100">Tiket Saya</router-link>
            <router-link to="/monitor" class="px-3 py-1.5 rounded-lg text-primary-700 bg-primary-50 hover:bg-primary-100 font-semibold">☁️ Panel UAS</router-link>
          </div>
        </div>

        <!-- Live Telemetry Pill + Auth -->
        <div class="flex items-center gap-3">
          <div v-if="lastTelemetry.serverId !== '-'" class="hidden lg:flex items-center gap-1.5 text-[11px] font-mono bg-slate-100 text-slate-700 px-2.5 py-1 rounded-full border border-slate-200">
            <span class="w-2 h-2 rounded-full bg-emerald-500"></span>
            <span>{{ lastTelemetry.serverId }}</span>
            <span v-if="lastTelemetry.cacheStatus !== '-'"
                  class="px-1.5 py-0.2 rounded font-bold"
                  :class="lastTelemetry.cacheStatus === 'HIT' ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'">
              CDN:{{ lastTelemetry.cacheStatus }}
            </span>
          </div>

          <template v-if="auth.isLoggedIn">
            <div class="hidden sm:flex items-center gap-2 text-sm text-gray-600">
              <div class="w-8 h-8 rounded-full bg-primary-100 text-primary-700 flex items-center justify-center font-bold text-xs uppercase">
                {{ auth.username.charAt(0) }}
              </div>
              <span class="font-medium">{{ auth.username }}</span>
              <span class="px-2 py-0.5 rounded-full text-xs font-medium"
                    :class="{
                      'bg-red-100 text-red-700':     auth.role === 'admin',
                      'bg-amber-100 text-amber-700': auth.role === 'eo',
                      'bg-blue-100 text-blue-700':   auth.role === 'customer',
                    }">
                {{ auth.role }}
              </span>
            </div>
            <button @click="handleLogout" class="btn text-sm px-3 py-1.5 text-gray-500 hover:text-danger-600 hover:bg-danger-50 rounded-lg">
              Logout
            </button>
          </template>
          <template v-else>
            <router-link to="/login"    class="btn text-sm px-4 py-1.5 text-primary-600 hover:bg-primary-50 rounded-lg font-medium">Login</router-link>
            <router-link to="/register" class="btn-primary text-sm px-4 py-1.5">Daftar</router-link>
          </template>
        </div>

      </div>
    </div>
  </nav>
</template>
