"use client";

import View from "@/views/manager/trip-report";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/trip-report"));
