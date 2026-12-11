"use client";

import View from "@/views/manager/full-view";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/full-view"));
