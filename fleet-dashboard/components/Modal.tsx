"use client";

import type { ReactNode } from "react";
import { Dialog } from "@/components/ui";

type ModalProps = {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  /** Optional action bar (Save / Cancel) that stays put while the body scrolls.
   *  A submit button here uses the HTML `form="<id>"` attribute. */
  footer?: ReactNode;
  size?: "md" | "lg";
};

/** The old name of <Dialog>, kept so every form keeps working as it was. */
export default function Modal(p: ModalProps) {
  return <Dialog {...p} />;
}
