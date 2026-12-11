"use client";

import View from "@/views/manager/trips/compare";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/trips/compare"));
