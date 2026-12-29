"use client";

import { useSyncExternalStore } from "react";

const key = "tracely.advanced.v1";
let fallback: boolean | undefined;

function read() {
  try {
    return fallback ?? (localStorage.getItem(key) === "1");
  } catch {
    return fallback ?? false;
  }
}

function setAdvanced(value: boolean) {
  try {
    localStorage.setItem(key, value ? "1" : "0");
    fallback = undefined;
  } catch {
    fallback = value;
  }
  window.dispatchEvent(new Event(key));
}

function subscribe(change: () => void) {
  window.addEventListener(key, change);
  window.addEventListener("storage", change);
  return () => {
    window.removeEventListener(key, change);
    window.removeEventListener("storage", change);
  };
}

export function useAdvancedMode() {
  return [useSyncExternalStore(subscribe, read, () => false), setAdvanced] as const;
}
