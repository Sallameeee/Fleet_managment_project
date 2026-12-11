"use client";

import View from "@/views/manager/evaluation/person";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/evaluation/person"));
