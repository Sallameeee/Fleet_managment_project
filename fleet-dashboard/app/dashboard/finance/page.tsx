"use client";

import View from "@/views/dashboard/finance";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/finance"));
