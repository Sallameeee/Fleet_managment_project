"use client";

import View from "@/views/manager/parent-reports";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/parent-reports"));
