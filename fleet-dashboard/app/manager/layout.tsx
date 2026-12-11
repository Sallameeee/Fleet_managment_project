"use client";

import View from "@/views/manager-layout";
import { withClassicLayout } from "@/lib/design";

export default withClassicLayout(View, () => import("@/classic/manager-layout"));
