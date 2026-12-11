"use client";

import View from "@/views/login";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/login"));
