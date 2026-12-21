"use client";

// Riders app part 2: one page in both designs (the classic shell wraps it too).
import View from "@/views/manager/absences";
import { withClassic } from "@/lib/design";

export default withClassic(View, () => import("@/views/manager/absences"));
