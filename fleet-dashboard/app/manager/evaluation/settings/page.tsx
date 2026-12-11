"use client";

import View from "@/views/manager/evaluation/settings";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/evaluation/settings"));
