import type { ButtonHTMLAttributes } from "react";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { loading?: boolean };

/** The one primary action of a form. While it works it keeps its words and its
 *  width, so nothing jumps; a thin ring says it is busy. */
export default function Button({ loading = false, disabled, children, className = "", ...props }: ButtonProps) {
  return (
    <button disabled={disabled || loading} aria-busy={loading || undefined} className={"btn btn-primary relative !h-[38px] " + (/\bw-auto\b/.test(className) ? "" : "w-full ") + className} {...props}>
      <span className={"inline-flex items-center gap-2" + (loading ? " opacity-0" : "")}>{children}</span>
      {loading && <span aria-hidden className="absolute h-4 w-4 animate-spin rounded-full border-2 border-current border-e-transparent" />}
    </button>
  );
}
