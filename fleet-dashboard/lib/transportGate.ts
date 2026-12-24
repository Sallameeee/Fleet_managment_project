"use client";

// Universities, schools and transport companies never share a screen. Someone
// signed in to a transport company who types a /manager address goes to their
// own pages (the server refuses the data anyway).

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { cachedManagerProfile } from "@/lib/manager";

export function useTransportCompany(): boolean {
  const path = usePathname(), router = useRouter();
  const [away, setAway] = useState(false);
  useEffect(() => {
    const look = () => {
      const on = cachedManagerProfile()?.module === "transport";
      setAway(on);
      if (on) router.replace("/transport/today");
      return on;
    };
    if (look()) return;
    const h = setTimeout(look, 2500); // the first visit: the profile arrives with the first answer
    return () => clearTimeout(h);
  }, [path, router]);
  return away;
}
