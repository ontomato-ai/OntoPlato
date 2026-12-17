import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

export const useUserStore = defineStore('user', () => {
  const token = ref(localStorage.getItem('accessToken') || '')
  const userInfo = ref({ username: 'plugin_user', name: '当前用户' })
  const isLoggedIn = computed(() => Boolean(token.value || localStorage.getItem('accessToken')))
  const isSuperuser = ref(false)

  function initUser() {
    token.value = localStorage.getItem('accessToken') || token.value
  }

  async function checkAuth() {
    initUser()
    return isLoggedIn.value
  }

  async function logout() {
    localStorage.removeItem('accessToken')
    localStorage.removeItem('refreshToken')
    token.value = ''
  }

  return { token, userInfo, isLoggedIn, isSuperuser, initUser, checkAuth, logout }
})
