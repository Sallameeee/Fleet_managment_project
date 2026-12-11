"use client";

import View from "@/views/dashboard/organizations-detail";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/organizations-detail"));
