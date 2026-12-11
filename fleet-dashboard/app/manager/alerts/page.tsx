"use client";

import View from "@/views/manager/alerts";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/alerts"));
