"use client";

import View from "@/views/manager/passengers";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/passengers"));
