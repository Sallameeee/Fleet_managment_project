"use client";

import View from "@/views/manager/profile-requests";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/classic/manager/profile-requests"));
