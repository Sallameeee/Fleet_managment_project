"use client";

import View from "@/views/manager/reports";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/reports"));
