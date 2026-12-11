"use client";

import View from "@/views/manager/history";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/history"));
