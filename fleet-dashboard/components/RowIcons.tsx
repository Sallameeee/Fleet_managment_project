// Small icons for table row actions (edit / delete), drawn from the shared set.
import { Ic } from "@/components/ui";

export function EditIcon({ size = 15 }: { size?: number }) {
  return <Ic n="edit" size={size} />;
}

export function TrashIcon({ size = 15 }: { size?: number }) {
  return <Ic n="trash" size={size} />;
}
