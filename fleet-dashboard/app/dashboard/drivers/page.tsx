"use client";

import View from "@/views/dashboard/drivers";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/drivers"));
