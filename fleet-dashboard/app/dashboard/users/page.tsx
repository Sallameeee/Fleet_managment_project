"use client";

import View from "@/views/dashboard/users";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/dashboard/users"));
