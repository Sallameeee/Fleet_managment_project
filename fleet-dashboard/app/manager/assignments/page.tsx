"use client";

import View from "@/views/manager/assignments";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/assignments"));
