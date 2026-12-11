"use client";

import View from "@/views/manager/logs/settings";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/logs/settings"));
