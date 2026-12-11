"use client";

import View from "@/views/dashboard/app-releases";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/app-releases"));
