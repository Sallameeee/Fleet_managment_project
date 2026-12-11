"use client";

import View from "@/views/track";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/track"));
