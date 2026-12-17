import { defineStore } from 'pinia'

export const useAuthzStore = defineStore('authz', () => {
  function hasSystemPermission() { return true }
  function hasProjectPermission() { return true }
  function isProjectMember() { return true }
  return { hasSystemPermission, hasProjectPermission, isProjectMember }
})
