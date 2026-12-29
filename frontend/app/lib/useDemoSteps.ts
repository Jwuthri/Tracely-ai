"use client";
import { useSyncExternalStore } from "react";
import { demoSnapshot, subscribeDemo, type DemoStep } from "./incidentDemo";

export function useDemoSteps() {
  const snapshot=useSyncExternalStore(subscribeDemo,demoSnapshot,()=>"");
  return (step:DemoStep)=>snapshot.split(",").includes(step);
}
