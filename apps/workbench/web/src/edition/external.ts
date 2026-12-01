import { computed, shallowRef, type ComputedRef } from "vue";
import type { NativeLayout } from "@ontomato/platform-web";

/*
 * The edition's external applications, installed once at startup. The platform's layout is mounted by the router, which
 * passes it no props, so the edition hands them over through this holder instead of threading them through the route.
 */
const installed = shallowRef<Record<string, NativeLayout>>({});

export function installExternalApps(apps: Record<string, NativeLayout>) {
  installed.value = apps;
}

export function useExternalApps(): ComputedRef<Record<string, NativeLayout>> {
  return computed(() => installed.value);
}
