"use client";

import View from "@/views/dashboard/eta-accuracy";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/eta-accuracy"));
