"use client";

import View from "@/views/manager/buses-today";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/buses-today"));
