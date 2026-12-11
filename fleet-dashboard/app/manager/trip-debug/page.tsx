"use client";

import View from "@/views/manager/trip-debug";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/trip-debug"));
