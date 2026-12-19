"use client";

// Clerk mode only — imported dynamically by AccountMenu, so the local/dev bundle never loads Clerk
// and these hooks never run outside <ClerkProvider>.
//
// The backend lets a Clerk session into a Clerk org's workspaces only when that org is the one
// in the verified token, so changing org has to go through Clerk: its OrganizationSwitcher calls
// `setActive`, which swaps the session token. A full reload then makes every server fetch (and
// `/auth/me`, which lists the workspaces) carry the new token; a client-side navigation would
// keep the old layout and its workspace list.
import { OrganizationSwitcher, useAuth } from "@clerk/nextjs";
import { useEffect, useRef } from "react";

import { orgChanged } from "@/app/lib/auth/scope";

export default function ClerkOrgSwitcher() {
  const { isLoaded, orgId } = useAuth();
  const atLoad = useRef<string | null | undefined>(undefined);

  useEffect(() => {
    if (!isLoaded) return;
    const now = orgId ?? null;
    if (atLoad.current === undefined) {
      atLoad.current = now;
      return;
    }
    // Home, not the current URL: a thread or case id from the old org does not exist in the new one.
    if (orgChanged(atLoad.current, now)) window.location.assign("/");
  }, [isLoaded, orgId]);

  return <OrganizationSwitcher />;
}
