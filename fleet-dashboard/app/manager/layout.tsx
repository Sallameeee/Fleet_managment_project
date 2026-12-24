"use client";

import View from "@/views/manager-layout";
import { withClassicLayout } from "@/lib/design";
import { useTransportCompany } from "@/lib/transportGate";

const Layout = withClassicLayout(View, () => import("@/classic/manager-layout"));

export default function ManagerArea({ children }: { children: React.ReactNode }) {
  const away = useTransportCompany(); // an employee-transport company has its own pages
  return away ? null : <Layout>{children}</Layout>;
}
