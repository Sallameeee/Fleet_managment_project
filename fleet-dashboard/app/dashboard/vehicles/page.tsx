"use client";

import View from "@/views/dashboard/vehicles";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/vehicles"));
