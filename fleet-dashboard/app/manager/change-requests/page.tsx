"use client";

import View from "@/views/manager/change-requests";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/change-requests"));
