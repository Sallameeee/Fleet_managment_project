"use client";

import View from "@/views/dashboard-layout";
import { withClassicLayout } from "@/lib/design";

export default withClassicLayout(View, () => import("@/classic/dashboard-layout"));
