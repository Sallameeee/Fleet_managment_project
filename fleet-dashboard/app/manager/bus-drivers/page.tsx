"use client";

import View from "@/views/manager/bus-drivers";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/bus-drivers"));
