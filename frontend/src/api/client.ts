import axios from 'axios'
import { useAuthStore } from '@/store/authStore'

const API_BASE = (import.meta.env.VITE_API_URL ?? '').trim().replace(/\/+$/, '').replace(/\/api$/, '')

export const apiClient = axios.create({
  baseURL: API_BASE,
  headers: { 'Content-Type': 'application/json' },
  timeout: 600_000, // 10-minute default (document processing can take a while)
})

// Attach JWT on every request
apiClient.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// Handle 401 globally
apiClient.interceptors.response.use(
  (response) => {
    if (String(response.headers['content-type']).includes('text/html') && !response.config.url?.startsWith('/api/reports/')) {
      throw new Error('The web host returned a page instead of API data. Check VITE_API_URL or the /api proxy.')
    }
    return response
  },
  (error) => {
    if (error.response?.status === 401) {
      useAuthStore.getState().logout()
      const authPages = ['/login', '/register', '/forgot-password', '/reset-password']
      const isOnAuthPage = authPages.some((p) => window.location.pathname.startsWith(p))
      if (!isOnAuthPage) {
        window.location.href = '/login'
      }
    }
    return Promise.reject(error)
  }
)

export default apiClient
