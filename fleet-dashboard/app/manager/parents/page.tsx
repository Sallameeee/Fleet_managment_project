"use client";

import View from "@/views/manager/parents";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/parents"));
