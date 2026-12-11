import type { InputHTMLAttributes } from "react";

type InputProps = InputHTMLAttributes<HTMLInputElement> & { label: string };

export default function Input({ label, id, className = "", ...props }: InputProps) {
  return (
    <label className="block">
      <span className="lbl">{label}</span>
      <input id={id} className={"field " + className} {...props} />
    </label>
  );
}
