"use client";

import View from "@/views/manager/directory";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/directory"));
