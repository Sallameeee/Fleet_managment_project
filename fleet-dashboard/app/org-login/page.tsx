"use client";

import View from "@/views/org-login";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/org-login"));
