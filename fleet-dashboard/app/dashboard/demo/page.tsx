"use client";

import View from "@/views/dashboard/demo";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/demo"));
