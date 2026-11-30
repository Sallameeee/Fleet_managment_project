"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

// The Performance page became part of the driver evaluation (its trip log is
// the "Trip log" tab there). Old links and bookmarks land on the new page.
export default function PerformanceRedirect() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/manager/evaluation");
  }, [router]);
  return null;
}
